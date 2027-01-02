# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Start, watch and stop a simulated ADSP with the kit."""
import unittest

from bridge import KIT, ROOT, Violation
from remote import ADSP, ANY, FATAL, HANDOVER, READY, SIGNAL, STOPPED, Device, Peer, RemoteBridge
from test_image import mbn, mdt, parts
from test_scm import AUTH, AVAILABLE, INIT, SETUP, SHUTDOWN, SUPPORTED, Secure

POLLS = 5
CODE, DTB = 1, 36
OFF, STARTING, RUNNING, CRASHED = range(4)
SAY = "{class: image, res: load_state, name: adsp, val: %s}"
# Metadata and memory of each part
PLACES = {DTB: (0x8_81230000, 0xa1380000), CODE: (0x8_81240000, 0xa1400000)}


class Firmware(Peer):
    """plan lists pauses after the start and the bits that go up then."""

    def __init__(self, device, **options):
        super().__init__(device, **options)
        self.plan = [(3, 0), (5, HANDOVER), (8, READY)]
        self.levels = 0
        self.since = None        # pauses since the start, or None while it is off
        self.stop_delay = 4      # None for one that does not answer
        self.asked = None
        self.requests = 0

    def start(self):
        self.since, self.levels, self.asked = 0, 0, None
        self.todo = list(self.plan)

    def tick(self):
        if self.since is None:
            return
        self.since += 1
        while self.todo and self.todo[0][0] <= self.since:
            self.raise_bits(self.todo.pop(0)[1])
        if self.asked is not None and self.since == self.asked:
            self.raise_bits(STOPPED)

    def raise_bits(self, bits):
        if not self.levels and not bits:
            self.boot()
        self.levels |= bits
        self.show(self.levels)

    def signal(self):
        super().signal()
        _, _, _, kernel, sleep = self.heard[-1]
        if kernel & ~1:
            raise Violation(f"request {kernel:#x}")
        if kernel and self.asked is None and self.since is not None:
            self.requests += 1
            if self.stop_delay is not None:
                self.asked = self.since + self.stop_delay


class World(Secure):
    """Secure world that owns the memory of the firmware, and the votes of the kernel."""

    def __init__(self, device, firmware):
        super().__init__()
        self.device, self.firmware = device, firmware
        self.processors = {CODE, DTB}
        self.steps = {CODE: "off", DTB: "off"}
        self.refused = set()     # function and processor of calls that fail
        self.images = {}         # segments and size, or no size for an image with a fixed place
        self.loaded = {CODE: [], DTB: []}
        self.powered = False
        self.partial = False     # some votes are gone after a failure
        self.refuse_power = set()
        self.asked = []          # every vote, also those that fail
        self.refuse_load = None
        self.story = []
        device.channel.accept = lambda text: self.story.append(text)

    def expect(self, processor, *steps):
        if self.steps[processor] not in steps:
            raise Violation(f"{processor} is {self.steps[processor]}")

    def finish(self, function, kinds, *arguments):
        result = super().finish(function, kinds, *arguments)
        if function in (AVAILABLE, SUPPORTED):
            return result
        processor = arguments[0]
        self.story.append((function, processor))
        if not self.powered or self.partial:
            raise Violation("call without power")
        if function == SHUTDOWN:
            if processor == DTB and self.steps[CODE] != "off":
                raise Violation("device tree first")
            if (function, processor) in self.refused:
                return 0, 5
            self.steps[processor] = "off"
            if processor == CODE:
                self.firmware.since = None
            return 0, 0
        if processor == CODE:
            self.expect(DTB, "runs")
        if function == INIT:
            self.expect(processor, "off")
            self.loaded[processor].clear()
            if arguments[1] != PLACES[processor][0]:
                raise Violation("metadata")
            step = "checked"
        elif function == SETUP:
            self.expect(processor, "checked")
            if arguments[1:3] != (PLACES[processor][1], self.images[processor][1]):
                raise Violation("memory")
            step = "placed"
        else:
            self.expect(processor, "placed" if self.images[processor][1] else "checked")
            if self.loaded[processor] != self.images[processor][0] or self.story.count(SAY % "on") != 1 + sum(
                    s == SAY % "off" for s in self.story):
                raise Violation("start of an incomplete image")
            step = "runs"
        # The secure world may keep the memory of a call that failed.
        self.steps[processor] = "broken" if (function, processor) in self.refused else step
        if (function, processor) in self.refused:
            return 0, 7
        if step == "runs" and processor == CODE:
            self.firmware.start()
        return 0, 0

    def tick(self):
        super().tick()
        self.firmware.tick()


class Kernel:
    """What the owner supplies. Writes carry the arguments and a read gets the answer."""

    def __init__(self, world):
        self.world = world
        self.words = [0]*7
        self.waiting = None

    def write(self, offset, value):
        self.words[offset // 4] = value
        self.waiting = offset

    def read(self, offset):
        world = self.world
        if offset == 0:
            on = bool(self.words[0])
            if self.waiting != 0 or (on == world.powered and not (on and world.partial)):
                raise Violation("vote without a change")
            if not on and world.steps[CODE] != "off" and world.firmware.levels & HANDOVER == 0:
                raise Violation("votes are still needed")
            world.asked.append(on)
            if on in world.refuse_power:
                world.partial = not on
                world.powered = not on
                return 0
            world.partial = False
            world.powered = on
            world.story.append("power" if on else "dark")
            return 1
        part, *segment = self.words[1:]
        processor = (DTB, CODE)[part]
        if self.waiting != 24 or world.steps[processor] not in ("checked", "placed"):
            raise Violation("write to protected memory")
        if world.refuse_load == (processor, segment[0]):
            return 0
        world.loaded[processor].append(segment)
        return 1


class AdspTest(RemoteBridge):
    def attach(self, version=1, table=None, build=mdt):
        device = self.start(Device())
        self.firmware = firmware = Firmware(device, version=version)
        device.controller.sent[SIGNAL] = firmware.signal
        self.world = world = device.secure = World(device, firmware)
        device.owner_of_adsp = Kernel(world)
        for op, *arguments in (("o", POLLS, device.size), ("I",), ("A", POLLS)):
            self.assertEqual(self.call(op, *arguments), [1])
        if version > 1:
            # It was up before and chose the version.
            firmware.boot()
        self.assertEqual(self.call("O"), [1])
        self.assertEqual(firmware.heard[-1], (version, 1, 0, 0, 1 << 12))
        self.assertEqual(self.call("G", 0), [0, OFF])
        for index, processor in enumerate((DTB, CODE)):
            self.image(index, processor, table or parts(base=PLACES[processor][1], count=index + 1), build)
        device.time = 0
        return device

    def image(self, index, processor, table, build=mdt):
        metadata, memory = PLACES[processor]
        data = build(table)
        self.assertEqual(self.call("i", index, metadata >> 12, memory >> 12, len(data), *data), [1])
        segments = [[i, 0 if build is mdt else s[1], s[3] - memory, s[4], s[5]]
                    for i, s in enumerate(table) if s[0] == 1]
        self.world.images[processor] = segments, 0x2000*(index + 1) + 0x3000 if table[1][6] & 1 << 27 else None

    def check_off(self, state=OFF):
        world = self.world
        self.assertEqual((world.steps, world.powered), ({CODE: "off", DTB: "off"}, False))
        said = [s for s in world.story if isinstance(s, str) and s.startswith("{")]
        self.assertEqual(said, [SAY % "on", SAY % "off"]*(len(said) // 2))
        self.assertEqual(self.call("P"), [state])

    def test_life(self):
        for version in (1, 2):
            device = self.attach(version)
            device.owner = 0
            for turn in range(3):
                self.world.story.clear()
                device.time = 0
                self.assertEqual(self.call("P"), [OFF])
                self.assertEqual(self.call("G", 0), [1, RUNNING])
                # One pause for the message and eight until the firmware is ready.
                self.assertEqual(device.time, 9)
                self.assertEqual(self.world.story, [
                    SAY % "on", "power", (INIT, DTB), (SETUP, DTB), (AUTH, DTB), (INIT, CODE), (SETUP, CODE),
                    (AUTH, CODE), "dark"])
                self.assertEqual((self.call("G", 0), self.call("P")), ([0, RUNNING], [RUNNING]))
                self.world.story.clear()
                self.assertEqual(self.call("X"), [1, OFF])
                self.assertEqual(self.world.story, ["power", (SHUTDOWN, CODE), (SHUTDOWN, DTB), SAY % "off", "dark"])
                self.assertEqual((self.firmware.requests, self.firmware.heard[-1][3]), (turn + 1, 0))
                self.assertEqual((device.time, self.call("X")), (14, [1, OFF]))
                self.assertEqual(self.world.steps, {CODE: "off", DTB: "off"})

    def test_old_bits(self):
        """What an earlier run left in the memory is not about this one."""
        self.attach()
        self.firmware.boot()
        for bits in (FATAL | READY, HANDOVER | FATAL | STOPPED):
            self.firmware.show(bits)
            self.assertEqual((self.call("G", 0), self.call("X")), ([1, RUNNING], [1, OFF]))
            self.check_off()
            self.firmware.show(0)
            self.assertEqual(self.call("P"), [OFF])
            self.firmware.show(bits)
            self.assertEqual(self.call("P"), [OFF])

    def test_late_handover(self):
        """The votes stay until the firmware has its own."""
        device = self.attach()
        self.firmware.plan = [(2, 0), (3, READY), (20, HANDOVER)]
        self.assertEqual((self.call("G", 0), self.world.powered), ([1, RUNNING], True))
        self.assertEqual((self.call("P"), self.world.powered), ([RUNNING], True))
        for _ in range(20):
            device.tick()
        self.assertEqual((self.call("P"), self.world.powered), ([RUNNING], False))
        # A stop before the handover needs no second vote.
        self.assertEqual(self.call("X"), [1, OFF])
        self.world.story.clear()
        self.assertEqual(self.call("G", 0), [1, RUNNING])
        self.assertEqual((self.call("X"), self.world.story.count("power")), ([1, OFF], 1))
        self.check_off()

    def test_failed_hand_back(self):
        """Votes that could not be taken back are tried again, but not while the kit waits."""
        self.attach()
        world = self.world
        world.refuse_power = {False}
        self.assertEqual((self.call("G", 0), world.asked), ([1, RUNNING], [True, False]))
        for tries in (1, 2):
            self.assertEqual((self.call("P"), world.asked), ([RUNNING], [True, False] + [False]*tries))
        world.refuse_power = set()
        self.assertEqual((self.call("P"), world.powered), ([RUNNING], False))
        self.assertEqual((self.call("P"), len(world.asked)), ([RUNNING], 5))
        self.assertEqual(self.call("X"), [1, OFF])
        self.check_off()
        # A stop needs all of them, and some may be gone.
        for refused, results in ((set(), [1]), ({True}, [0, 0, 1])):
            world.refuse_power = {False}
            self.assertEqual(self.call("G", 0), [1, RUNNING])
            world.asked.clear()
            world.refuse_power = refused
            for result in results:
                if result:
                    world.refuse_power = set()
                self.assertEqual(self.call("X")[0], result)
            self.assertEqual(world.asked, [True]*len(results) + [False])
            self.check_off()
        # The next start does not give them back early.
        self.firmware.plan = [(2, 0), (3, READY)]
        self.assertEqual((self.call("G", 0), self.call("P"), world.powered), ([1, RUNNING], [RUNNING], True))

    def test_hand_over_after_a_crash(self):
        """The votes are needed to stop a processor, whatever its bits say."""
        self.attach()
        self.firmware.plan = [(2, 0), (3, READY)]
        self.assertEqual(self.call("G", 0), [1, RUNNING])
        self.world.refused = {(SHUTDOWN, CODE)}
        self.assertEqual(self.call("X"), [0, CRASHED])
        self.firmware.raise_bits(HANDOVER)
        self.assertEqual((self.call("P"), self.call("P"), self.world.powered), ([CRASHED], [CRASHED], True))
        self.world.refused = set()
        self.assertEqual(self.call("X"), [1, OFF])
        self.check_off()

    def test_watchdog(self):
        """One that hangs is not asked to stop, which it could not hear."""
        device = self.attach()
        self.assertEqual(self.call("W"), [OFF])
        for _ in range(2):
            self.assertEqual(self.call("G", 0), [1, RUNNING])
            self.firmware.stop_delay, device.time = None, 0
            self.assertEqual((self.call("W"), self.call("P"), self.call("W")), ([CRASHED],)*3)
            self.assertEqual((self.call("X"), self.firmware.requests, device.time), ([1, OFF], 0, 1))
            self.check_off()

    def test_single_files(self):
        self.attach(build=mbn)
        self.assertEqual((self.call("G", 0), self.call("X")), ([1, RUNNING], [1, OFF]))

    def test_fixed_place(self):
        self.attach()
        for index, processor in enumerate((DTB, CODE)):
            self.image(index, processor, parts(False, PLACES[processor][1], 2))
        self.assertEqual(self.call("G", 0), [1, RUNNING])
        self.assertNotIn(SETUP, [s[0] for s in self.world.story])

    def test_refused(self):
        """After a failure everything is as before and the next start works."""
        self.attach()
        world = self.world
        failures = [("refused", {(function, processor)}) for function in (INIT, SETUP, AUTH)
                    for processor in (DTB, CODE)]
        failures += [("refuse_load", (processor, index)) for processor in (DTB, CODE) for index in (1, 2)]
        failures += [("refuse_power", {True})]
        for name, value in failures:
            old = getattr(world, name)
            setattr(world, name, value)
            self.assertEqual(self.call("G", 0), [0, OFF], (name, value))
            self.check_off()
            if value in ({(INIT, DTB)}, (DTB, 1)):
                self.assertNotIn((SHUTDOWN, CODE), world.story)
            setattr(world, name, old)
            self.assertEqual((self.call("G", 0), self.call("X")), ([1, RUNNING], [1, OFF]))
            self.check_off()
            world.story.clear()

    def test_missing_image(self):
        self.attach()
        entries = self.world.entries
        self.assertEqual((self.call("G", 1), self.world.entries), ([0, OFF], entries))
        self.assertEqual((self.call("G", 2), self.world.story), ([0, OFF], []))

    def test_unknown_processor(self):
        self.attach()
        for processor in (DTB, CODE):
            self.world.processors.remove(processor)
            self.assertEqual((self.call("G", 0), self.world.story), ([0, OFF], []))
            self.world.processors.add(processor)

    def test_no_message(self):
        device = self.attach()
        device.channel.broken = True
        self.assertEqual((self.call("G", 0), self.world.story), ([0, OFF], [SAY % "on"]))
        device.channel.broken = False
        self.world.story.clear()
        self.assertEqual(self.call("G", 0), [1, RUNNING])
        # The processor is off in any case, but the message is missing.
        device.channel.broken = True
        self.assertEqual((self.call("X"), self.world.steps[CODE], self.world.powered), ([0, CRASHED], "off", False))
        device.channel.broken = False
        self.assertEqual((self.call("X"), self.world.powered), ([1, OFF], False))

    def test_never_ready(self):
        device = self.attach()
        for plan, pauses in (([(3, 0)], 5000), ([], 5000), ([(3, 0), (5001, READY)], 5000)):
            self.firmware.plan = plan
            device.time = 0
            self.assertEqual(self.call("G", 0), [0, OFF])
            self.assertEqual(device.time, pauses + 2)
            self.check_off()
        self.firmware.plan = [(3, 0), (5000, READY)]
        self.assertEqual(self.call("G", 0), [1, RUNNING])

    def test_crash_at_start(self):
        device = self.attach()
        for plan, pauses in (([(3, 0), (6, FATAL)], 6), ([(3, 0), (7, FATAL | READY)], 7)):
            self.firmware.plan = plan
            device.time = 0
            self.assertEqual((self.call("G", 0), device.time), ([0, OFF], pauses + 2))
            self.check_off()

    def test_crash(self):
        device = self.attach()
        for turn in range(2):
            self.assertEqual(self.call("G", 0), [1, RUNNING])
            self.firmware.raise_bits(FATAL)
            self.assertEqual((self.call("P"), self.call("P"), self.call("G", 0)), ([CRASHED], [CRASHED], [0, CRASHED]))
            # It may have died with the lock.
            device.owner, device.dead = ADSP + 1, {ADSP}
            self.assertEqual((self.call("X"), self.firmware.requests, device.owner), ([1, OFF], 0, 0))
            self.check_off()

    def test_crash_while_stopping(self):
        device = self.attach()
        self.assertEqual(self.call("G", 0), [1, RUNNING])
        self.firmware.stop_delay = None
        self.firmware.todo = [(self.firmware.since + 3, FATAL)]
        device.time = 0
        self.assertEqual((self.call("X"), device.time), ([1, OFF], 4))
        self.check_off()

    def test_deaf(self):
        device = self.attach()
        for delay, pauses in ((None, 5000), (5001, 5000), (4999, 4999), (0, 5000)):
            self.assertEqual(self.call("G", 0), [1, RUNNING])
            self.firmware.stop_delay, device.time = delay, 0
            self.assertEqual((self.call("X"), device.time), ([1, OFF], pauses + 1))
            self.check_off()

    def test_no_way_back(self):
        """Nothing else is taken back while the secure world keeps the memory."""
        device = self.attach()
        for processor in (CODE, DTB):
            for ready in (True, False):
                self.world.refused = {(SHUTDOWN, processor)}
                self.firmware.plan = [(3, 0), (5, READY)] if ready else [(3, 0), (5, FATAL)]
                self.assertEqual(self.call("G", 0), [1, RUNNING] if ready else [0, CRASHED])
                self.firmware.raise_bits(READY)
                for _ in range(2):
                    self.assertEqual(self.call("X"), [0, CRASHED])
                    self.assertEqual((self.world.powered, self.world.story[-1]), (True, (SHUTDOWN, processor)))
                self.assertEqual((self.call("P"), self.call("G", 0)), ([CRASHED], [0, CRASHED]))
                self.world.refused = set()
                self.assertEqual(self.call("X"), [1, OFF])
                self.check_off()

    def test_no_power_to_stop(self):
        self.attach()
        self.assertEqual(self.call("G", 0), [1, RUNNING])
        self.world.refuse_power = {True}
        self.assertEqual((self.call("X"), self.world.steps[CODE]), ([0, CRASHED], "runs"))
        self.world.refuse_power = {False}
        self.assertEqual((self.call("X"), self.world.steps[CODE], self.world.powered), ([0, CRASHED], "off", True))
        self.world.refuse_power = set()
        self.assertEqual(self.call("X"), [1, OFF])
        self.check_off()

    def test_stuck_lock(self):
        device = self.attach()
        self.assertEqual(self.call("G", 0), [1, RUNNING])
        device.owner, device.dead, device.stuck = ADSP + 1, {ADSP}, True
        self.assertEqual(self.call("X"), [0, CRASHED])
        device.stuck = False
        self.assertEqual((self.call("X"), device.owner), ([1, OFF], 0))

    def test_reason(self):
        device = self.attach()
        self.assertEqual(self.call("R", 50), [0])
        at = device.allocate(ANY, 423, 81)
        for text, size, want in ((b"", 50, b""), (b"qdsp6 halted", 50, b"qdsp6 halted"), (b"a", 2, b"a"),
                                 (b"a", 1, b""), (b"abcdef", 6, b"abcde"), (b"\xfe\x80\1", 9, b"\xfe\x80\1"),
                                 (b"a\0a", 9, b"a"), (b"x"*81, 100, b"x"*81)):
            device.data[at:at + 81] = text.ljust(81, b"\0")
            self.assertEqual(self.call("R", size), [int(bool(want)), *want])


if __name__ == "__main__":
    unittest.main()
