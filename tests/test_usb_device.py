# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the USB device kit against a simulated controller, its shared memory and a host."""
import unittest

from bridge import ONES, Violation
from usb import CONFIG2, CONTROLLER, CORE, DEVICE, SLEEP, STATUS, USB30, USB31, USB32, V190, V200, VBUS2, VBUS3
from usb import Hardware, RUN, SOFT_RESET, UsbBoard

MEMORY, SIZE = 0x40000000, 0x4000   # the shared memory as the kit sees it
BUS = 0x987653000                   # and as the controller does
FIFO, EVENT_LOW, EVENT_HIGH, EVENT_SIZE, EVENT_COUNT = 0xc300, 0xc400, 0xc404, 0xc408, 0xc40c
PARAMS0, PARAMS3, PARAMS6, CONFIG, REPORTS, ENABLED, COMMANDS = 0xc140, 0xc14c, 0xc158, 0xc700, 0xc708, 0xc720, 0xc800
RING = 0x1000
SUPER, HIGH, FULL = 4, 0, 1
CONFIGURE, RESOURCE, STALL, CLEAR, BEGIN, UPDATE, END, NEW = 1, 2, 4, 5, 6, 7, 8, 9
GONE, RESET, CONNECTED, WAKEUP, SUSPEND, FRAME, OVERFLOW = 0, 1, 2, 4, 6, 7, 11   # events of the device
COMPLETE, PROGRESS, NOT_READY, COMMAND_DONE = 1, 2, 3, 7                          # and of an endpoint
OWNED, LAST, CHAINED, GO_ON, SHORT_TOO, TELL = 1, 2, 4, 8, 1 << 10, 1 << 11
NORMAL, SETUP, STATUS2, STATUS3, DATA, LINK = 1, 2, 3, 4, 5, 8
PENDING, IN_PROGRESS = 2, 4         # results in a block


class Block:
    """A transfer block that the controller has fetched."""

    def __init__(self, at, words):
        low, high, size, self.flags = words
        self.at, self.address, self.size = at, high << 32 | low, size & 0xffffff
        self.left, self.type = self.size, self.flags >> 4 & 63


class Pipe:
    def __init__(self):
        self.packet = self.reports = self.type = 0
        self.ready = self.resource = self.stalled = False
        self.active = self.ending = self.dead = False
        self.blocks, self.next = [], 0
        self.toggle = 0
        self.params = [0, 0, 0]
        self.command, self.until = 0, None   # end of the command, or None without one


class Request:
    """A control transfer as the host sees it."""

    def __init__(self, setup, data=b"", wrong=False, patient=True):
        self.setup, self.data, self.wrong, self.patient = bytes(setup), data, wrong, patient
        self.length = int.from_bytes(self.setup[6:], "little")
        self.into = bool(self.length and self.setup[0] & 0x80)
        self.got, self.sent, self.ended, self.result = b"", 0, False, None


class DeviceHardware(Hardware):
    """The controller raises Violation for whatever its manual does not allow."""

    def __init__(self, *args, width=64, extra=0, ends=(16, 16), fifo=0x180, **settings):
        self.width, self.extra, self.ends, self.fifo = width, extra, ends, fifo
        self.memory = bytearray(b"\xa5" * SIZE)
        self.buffers = {}        # what the owner lends, by address
        self.latency = 2         # microseconds of a command
        self.halt_ms = 3         # until the controller has halted, or None for never
        self.commands = 0
        self.fails_command = None
        self.host_speed = SUPER
        super().__init__(*args, **settings)
        self.forget()

    def forget(self):
        """What a reset leaves."""
        self.d = {EVENT_LOW: 0, EVENT_HIGH: 0, EVENT_SIZE: 0, CONFIG: 0x00480bff, REPORTS: 0, ENABLED: 0}
        self.pipes = [Pipe() for _ in range(32)]
        self.count, self.head = 0, 0
        self.running, self.halting = False, None
        self.cable = self.asleep = False
        self.speed = None
        self.request, self.waiting, self.phase, self.told = None, None, "setup", False
        self.address = 0         # that the host uses
        self.sends, self.wants, self.got = {}, {}, {}
        self.toggles = dict.fromkeys(range(32), 0)
        self.stalls = set()

    def reset_core(self):
        super().reset_core()
        self.r[CORE + DEVICE] |= 1 << 19 | 0xf << 9   # LPM, as another driver would leave it
        self.forget()

    def end_reset(self):
        super().end_reset()
        cable = self.cable
        self.forget()
        self.cable = cable

    def bad(self, message, pipe=None):
        """A lost write can make a command senseless. Then the controller does nothing useful."""
        if not self.lost:
            raise Violation(message)
        if pipe:
            pipe.dead = True

    # Memory

    def word(self, at):
        return int.from_bytes(self.memory[at:at + 4], "little")

    def put(self, at, value):
        self.memory[at:at + 4] = value.to_bytes(4, "little")

    def read(self, address):
        if not MEMORY <= address < MEMORY + SIZE:
            return super().read(address)
        at = address - MEMORY
        if self.memory is None:
            raise Violation("the memory has been returned")
        if at < RING and (at - self.head) % RING >= self.count:
            self.bad("read of an event that has not come")
        return self.word(at)

    def write(self, address, value):
        if address == SLEEP:
            self.time += value
            self.work()
            return
        if not MEMORY <= address < MEMORY + SIZE:
            super().write(address, value)
            return
        at = address - MEMORY
        if self.memory is None:
            raise Violation("the memory has been returned")
        if at < RING and not self.halted and (at - self.head) % RING >= self.count:
            self.bad("write of an event that has not come")
        for pipe in self.pipes:
            if pipe.active and any(block.at <= at < block.at + 16 for block in pipe.blocks):
                raise Violation("write of a block that the controller has")
        self.put(at, value)

    def region(self, address, size):
        """The memory behind an address of the controller and where it starts there."""
        if BUS <= address and address + size <= BUS + SIZE:
            return self.memory, address - BUS
        for start, data in self.buffers.items():
            if start <= address and address + size <= start + len(data):
                return data, address - start
        raise Violation(f"the controller uses {size:#x} bytes at {address:#x}")

    def uses(self, start, size):
        """Whether the controller could still touch a buffer."""
        return any(pipe.active and block.address < start + max(size, 1) and start < block.address + max(block.size, 1)
                   for pipe in self.pipes for block in pipe.blocks)

    # Events

    def event(self, value):
        if not self.running and self.halting is None:
            return
        free = self.d[EVENT_SIZE] & 0xffff
        if self.count >= free - 4:
            if self.count == free - 4 and value != 1 | OVERFLOW << 8:
                self.event(1 | OVERFLOW << 8)
            if self.count > free - 4 or value != 1 | OVERFLOW << 8:
                return
        self.put((self.head + self.count) % RING, value)
        self.count += 4

    def device_event(self, kind, info=0):
        if self.d[REPORTS] >> kind & 1:
            self.event(1 | kind << 8 | info << 16)

    def pipe_event(self, number, kind, status=0):
        if self.pipes[number].reports >> 8 & 1 << kind - 1:
            self.event(number << 1 | kind << 6 | status << 12)

    def interrupt(self):
        return bool(self.count and not self.d[EVENT_SIZE] >> 31)

    # Registers

    def read_core(self, offset):
        if offset == STATUS:
            return super().read_core(offset) & ~7 | (self.speed or 0)
        if offset in (PARAMS0, PARAMS3, PARAMS6):
            return {PARAMS0: 0x40200048 | self.width << 8, PARAMS6: 0x07feb000 | self.extra << 8,
                    PARAMS3: 0x0a000000 | sum(self.ends) << 12 | self.ends[1] << 18}[offset]
        if FIFO <= offset < FIFO + 0x40:
            return 0x01000000 + (offset - FIFO) * 0x100000 | self.fifo
        if offset == EVENT_COUNT:
            return self.count
        if offset in self.d:
            return self.d[offset]
        if COMMANDS <= offset < COMMANDS + 0x200 and offset & 15 == 12:
            pipe = self.pipes[(offset - COMMANDS) >> 4]
            return pipe.command | (pipe.until is not None) << 10
        return super().read_core(offset)

    def write_core(self, offset, value):
        if offset == DEVICE and not value & SOFT_RESET and self.resetting is None:
            self.write_control(value)
        elif offset == EVENT_COUNT:
            if value & 3 or value > self.count:
                self.bad("more events acknowledged than there were")
            value = min(value, self.count)
            self.head, self.count = (self.head + value) % RING, self.count - value
        elif offset in self.d:
            self.write_setting(offset, value)
        elif COMMANDS <= offset < COMMANDS + 0x200:
            self.write_command((offset - COMMANDS) >> 4, offset >> 2 & 3, value)
        elif offset in (VBUS2, VBUS3) and not self.halted:
            self.change(CORE + offset, value, CONTROLLER[offset][1])
        else:
            super().write_core(offset, value)
        self.sense()

    def write_setting(self, offset, value):
        old = self.d[offset]
        if offset in (EVENT_LOW, EVENT_HIGH) and not self.halted:
            raise Violation("the events move while the controller runs")
        if offset == EVENT_SIZE and (old ^ value) & 0xffff and not self.halted:
            raise Violation("the events move while the controller runs")
        if offset == CONFIG:
            lanes = 3 << 30 if self.core[0] == USB32 else 0
            if (old ^ value) & ~(0x7f << 3 if not self.halted else 0x3ff | 1 << 22 | lanes):
                raise Violation("a setting of somebody else")
        if offset == ENABLED and any(old & ~value & 1 << i and pipe.active for i, pipe in enumerate(self.pipes)):
            raise Violation("an endpoint goes away during its transfer")
        self.d[offset] = value
        if offset == EVENT_SIZE and self.halted:
            self.head = self.count = 0

    def write_control(self, value):
        old = self.r[CORE + DEVICE]
        if (old ^ value) & ~(RUN | 1 << 19 | 0xf << 9 | 0xf << 5 | 0xf << 1):
            raise Violation("a setting of somebody else")
        if value & 0xf << 5 not in (0, 5 << 5):
            raise Violation("request of another state of the link")
        self.r[CORE + DEVICE] = value & ~(0xf << 5) | old & 0xf << 5
        if value & ~old & RUN:
            self.check_start(value)
            self.running, self.halted = True, False
        if old & ~value & RUN:
            self.device_event(SUSPEND, 3)
            self.running, self.speed = False, None
            self.halting = self.time
            self.phase, self.request, self.waiting = "setup", None, None

    def check_start(self, value):
        address = self.d[EVENT_HIGH] << 32 | self.d[EVENT_LOW]
        if address != BUS or self.d[EVENT_SIZE] & 0xffff != RING:
            self.bad("no memory for the events")
        if value & (1 << 19 | 0xf << 9 | 0xf << 1):
            self.bad("the link may sleep or is under test")
        if self.d[CONFIG] & 1 << 22 or self.d[CONFIG] >> 3 & 0x7f or self.d[CONFIG] & 7 != (
                SUPER if self.r[CORE + VBUS3] and self.fast else HIGH):
            self.bad("the controller has other settings")
        if self.core[0] == USB32 and self.d[CONFIG] >> 30:
            self.bad("the controller may use two lanes")
        if self.d[ENABLED] != 3 or not self.pipes[0].active or any(pipe.packet != 512 for pipe in self.pipes[:2]):
            self.bad("nobody listens to the host")

    # Commands

    def write_command(self, number, word, value):
        pipe = self.pipes[number]
        if pipe.until is not None:
            raise Violation("the last command has not ended")
        if word < 3:
            pipe.params[2 - word] = value     # the last register has the first parameter
            return
        if value & ~0x7f0fff or not value & 1 << 10 != (value & 0x10f == UPDATE):   # only this one has no end
            raise Violation(f"command {value:#x}")
        if value & 0xf == UPDATE:
            self.update(number, pipe, value >> 16)
            return
        self.commands += 1
        pipe.command, pipe.until = value & ~(1 << 10), self.time + self.latency
        if self.commands == self.fails_command:
            pipe.command |= 1 << 12
            if value & 0x100:
                self.event(number << 1 | COMMAND_DONE << 6 | 1 << 12 | (value & 15) << 24)
            return
        if value & 0xf == END:
            self.check_end(number, pipe, value)
            return
        {CONFIGURE: self.configure, RESOURCE: self.take_resource, STALL: self.stall, CLEAR: self.clear,
         BEGIN: self.begin, NEW: self.new}[value & 0xf](number, pipe, value >> 16)
        if value & 0x100:
            raise Violation("nobody waits for this report")

    def new(self, number, pipe, first):
        if number or first not in (0, 2):
            raise Violation("new configuration at a wrong place")
        for other in self.pipes[first:]:
            if other.active:
                raise Violation("new configuration during a transfer")
            other.resource = False

    def configure(self, number, pipe, _):
        first, second, third = pipe.params
        packet, burst, action = first >> 3 & 0x7ff, first >> 22 & 15, first >> 30
        if third or second >> 25 != number or first >> 17 & 31 != (number >> 1 if number & 1 else 0):
            return self.bad("settings of another endpoint", pipe)
        if number < 2:
            fits = first >> 1 & 3 == 0 and not burst and packet in (64, 512) and second >> 8 & 0x1ffff == 5
            if action not in (0, 2) or (action == 0) != self.halted:
                return self.bad("the control endpoint starts over", pipe)
        else:
            fits = first >> 1 & 3 in (2, 3) and packet and second >> 8 & 0xff == 2
            if action or pipe.active:
                return self.bad("an endpoint changes during its transfer", pipe)
            pipe.toggle = 0
        if not fits:
            return self.bad("senseless settings", pipe)
        pipe.packet, pipe.reports, pipe.type, pipe.ready = packet, second, first >> 1 & 3, True
        pipe.burst, pipe.interval = burst + 1, second >> 16 & 0xff

    def take_resource(self, number, pipe, _):
        if pipe.resource or not pipe.ready or pipe.params != [1, 0, 0]:
            return self.bad("resource of an endpoint", pipe)
        pipe.resource = True

    def stall(self, number, pipe, _):
        if pipe.active or number == 1 or not pipe.ready:
            return self.bad("stall during a transfer", pipe)
        pipe.stalled = True
        if not number:
            if self.phase != "setup" and self.request and not self.waiting:
                self.request.result = "stall"
            self.phase, self.told = "setup", False

    def clear(self, number, pipe, _):
        if pipe.active or number < 2:
            return self.bad("end of a stall during a transfer", pipe)
        pipe.stalled, pipe.toggle = False, 0

    def begin(self, number, pipe, _):
        address = pipe.params[0] << 32 | pipe.params[1]
        if self.asleep:
            raise Violation("a transfer starts while the link sleeps")
        if pipe.active or pipe.stalled and number > 1 or not pipe.resource or not self.d[ENABLED] >> number & 1:
            return self.bad("an endpoint cannot start", pipe)
        if address & 15 or not BUS + RING <= address < BUS + SIZE:
            return self.bad(f"blocks at {address:#x}", pipe)
        pipe.next, pipe.blocks, pipe.active, pipe.ending = address - BUS, [], True, False
        self.fetch(pipe)
        if not pipe.blocks:
            return self.bad("a transfer without a block", pipe)
        pipe.command |= self.resource_of(number) << 16
        if number < 2:
            self.check_control(number, pipe)

    @staticmethod
    def resource_of(number):
        return number * 3 % 128

    def update(self, number, pipe, resource):
        if not pipe.active or pipe.ending or resource != self.resource_of(number) or number < 2:
            return self.bad("more blocks for a transfer that does not run", pipe)
        self.fetch(pipe)

    def check_end(self, number, pipe, value):
        """A control transfer may have come to its end just before, with a report that nobody has read."""
        queued = [self.word((self.head + i) % RING) & 0x3ff for i in range(0, self.count, 4)]
        if number < 2 and number << 1 | COMPLETE << 6 in queued:
            self.event(number << 1 | COMMAND_DONE << 6 | 1 << 12 | END << 24)
            return
        if not pipe.active or pipe.ending or value >> 16 != self.resource_of(number) or not value & 0x100:
            self.bad("end of a transfer that does not run", pipe)
        pipe.ending = True

    def fetch(self, pipe):
        while True:
            words = [self.word(pipe.next + i) for i in range(0, 16, 4)]
            if not words[3] & OWNED or pipe.blocks and pipe.blocks[-1].flags & LAST:
                return
            block = Block(pipe.next, words)
            if block.type == LINK:
                pipe.next = block.address - BUS
                if words[3] != OWNED | LINK << 4 or not 0x1200 <= pipe.next < 0x3000:
                    raise Violation("link to nowhere")
                continue
            if any(other.at == block.at for other in pipe.blocks):
                raise Violation("the controller meets its first block again")
            if block.size or block.type != NORMAL:
                self.region(block.address, block.size)
            pipe.blocks.append(block)
            pipe.next += 16
            self.check_block(pipe, block)

    def check_block(self, pipe, block):
        if pipe in self.pipes[:2]:
            return
        receives = not self.pipes.index(pipe) & 1
        want = OWNED | TELL | NORMAL << 4 | (GO_ON if receives else 0)
        if block.flags != want or receives and (not block.size or block.size % pipe.packet):
            raise Violation(f"block with flags {block.flags:#x} for {block.size:#x} bytes")

    def check_control(self, number, pipe):
        kinds, last = [block.type for block in pipe.blocks], pipe.blocks[-1]
        if last.flags & (LAST | TELL | SHORT_TOO) != LAST | TELL | SHORT_TOO or any(
                block.flags & (LAST | CHAINED | SHORT_TOO) != CHAINED | SHORT_TOO for block in pipe.blocks[:-1]):
            raise Violation("the blocks of a control transfer have no end")
        request, total = self.request, sum(block.size for block in pipe.blocks)
        if kinds == [SETUP]:
            fits = not number and last.size == 8 and self.phase == "setup"
        elif self.phase == "data" and set(kinds) == {DATA}:
            fits = number == request.into and (number or total and not total % pipe.packet)
        elif self.phase == "status" and self.told and len(kinds) == 1:
            fits = (number, last.type, last.size) == ((not request.into, STATUS3, 0) if request.length else
                                                      (1, STATUS2, 0))
        else:
            fits = False
        if not fits:
            raise Violation(f"blocks {kinds} of {total:#x} bytes for endpoint {number} in the {self.phase} stage")

    # Time

    def tick(self):
        super().tick()
        self.work()

    def work(self):
        """One step of the controller and the host. True if there can be another one."""
        busy = False
        for number, pipe in enumerate(self.pipes):
            # A setup packet that nobody has read holds up the end of other transfers.
            if pipe.until is None or pipe.ending and number > 1 and self.waiting:
                continue
            busy = True
            if self.time >= pipe.until:
                pipe.until = None
                if pipe.ending:
                    self.end(number, pipe)
        if self.halting is not None:
            if self.halt_ms is not None and self.time >= self.halting + 1000 * self.halt_ms and not self.count:
                self.halted, self.halting = True, None
                for pipe in self.pipes:
                    pipe.active = pipe.ending = False
                    pipe.until = None
            return True
        if not self.running or self.speed is None or self.asleep:
            return busy
        busy |= self.control()
        for number in range(2, 32):
            busy |= self.move(number, self.pipes[number])
        return busy

    def end(self, number, pipe):
        """The controller writes back the block that it was at, but nobody knows its result."""
        for block in pipe.blocks[:1]:
            self.write_back(block, IN_PROGRESS if block.left < block.size else 0)
        pipe.active = pipe.ending = False
        pipe.blocks = []
        self.event(number << 1 | COMMAND_DONE << 6 | END << 24)

    def write_back(self, block, result=0):
        self.put(block.at + 8, block.left | result << 28)
        self.put(block.at + 12, block.flags & ~OWNED)

    def store(self, block, data):
        memory, at = self.region(block.address, block.size)
        at += block.size - block.left
        memory[at:at + len(data)] = data
        block.left -= len(data)

    def load(self, block, size):
        memory, at = self.region(block.address, block.size) if block.size else (b"", 0)
        at += block.size - block.left
        block.left -= size
        return bytes(memory[at:at + size])

    # The host

    def sense(self):
        """It sees a device once that runs and has reported VBUS."""
        cable = self.running and bool(self.r[CORE + VBUS2] >> 20 & 1)
        if cable == self.cable:
            return
        self.cable = cable
        if cable:
            self.connect()
        elif self.running:
            self.leave()
            self.device_event(GONE)

    def leave(self):
        self.speed, self.asleep = None, False
        self.request, self.waiting, self.phase, self.told = None, None, "setup", False
        self.sends, self.wants, self.got, self.stalls = {}, {}, {}, set()

    def connect(self):
        """Every connection starts with a reset. The address is gone with it."""
        self.leave()
        self.device_event(RESET)
        self.speed = self.host_speed if self.fast or self.host_speed != SUPER else HIGH
        self.address = 0
        self.toggles = dict.fromkeys(range(32), 0)
        self.device_event(CONNECTED)

    def sleep(self, on):
        self.asleep = on
        self.device_event(*((SUSPEND, 3) if on else (WAKEUP, 0)))

    def ask(self, setup, data=b"", **settings):
        """Start a control transfer, even if the last one has not ended."""
        request = Request(setup, data, **settings)
        if self.request and self.request.result is None:
            self.request.result = "given up"
        if self.phase == "setup":
            self.request = request
        self.waiting = request
        return request

    def control(self):
        """A setup packet is never refused. It waits until somebody can read it."""
        if self.waiting and self.phase == "setup":
            return self.deliver()
        if self.phase == "data":
            return self.move_control()
        if self.phase == "status":
            return self.move_status()
        return False

    def deliver(self):
        pipe = self.pipes[0]
        if not pipe.active or pipe.ending or pipe.dead or self.pipes[0].blocks[0].type != SETUP:
            return False
        if self.d[CONFIG] >> 3 & 0x7f != self.address:
            self.bad("the device does not listen to its address")
            return False
        if pipe.packet != (512 if self.speed == SUPER else 64):
            self.bad("control packets of another speed")
        self.request, self.waiting = self.waiting, None
        pipe.stalled, self.told = False, False
        self.store(pipe.blocks[0], self.request.setup)
        self.phase = "data" if self.request.length else "status"
        self.finish(0)
        return True

    def finish(self, number, result=0):
        """Write the blocks of a control transfer back. The host may have left the last ones out."""
        pipe = self.pipes[number]
        for block in pipe.blocks:
            self.write_back(block, result)
        pipe.active, pipe.blocks = False, []
        self.pipe_event(number, COMPLETE, result)

    def tell(self, number, status):
        if self.told:
            return False
        self.told = True
        self.pipe_event(number, NOT_READY, status | 8)
        return True

    def move_control(self):
        request = self.request
        number = int(request.into)
        pipe = self.pipes[number]
        if self.waiting:
            if not pipe.active or pipe.ending:
                return self.tell(number, 1)
            self.next_phase()
            self.finish(number, PENDING)
            return True
        if request.wrong:
            return self.tell(1 - number, 1)
        if not pipe.active or pipe.ending:
            return self.tell(number, 1)
        if pipe.dead or not pipe.blocks:
            return False
        block = next((b for b in pipe.blocks if b.left or not b.size and b is pipe.blocks[-1]), pipe.blocks[-1])
        if request.into:
            size = min(pipe.packet, block.left)
            request.got += self.load(block, size)
            ended = size < pipe.packet or len(request.got) >= request.length
            over = not any(b.left for b in pipe.blocks) and (ended or block is pipe.blocks[-1])
            if ended and not over or over and not ended:
                raise Violation("the host and the device disagree about the end of the data")
        else:
            data = request.data[request.sent:request.sent + pipe.packet]
            request.sent += len(data)
            ended = over = len(data) < pipe.packet or request.sent >= request.length
            while data:
                block = next(b for b in pipe.blocks if b.left)
                part, data = data[:block.left], data[block.left:]
                self.store(block, part)
        if over:
            self.next_phase()
            self.finish(number)
        return True

    def next_phase(self):
        self.phase, self.told = "status", False

    def move_status(self):
        request = self.request
        number = int(not request.into)
        pipe = self.pipes[number]
        if not request.patient and not self.waiting:
            return False
        if not pipe.active or pipe.ending:
            return self.tell(number, 2)
        if pipe.dead or pipe.blocks[0].type not in (STATUS2, STATUS3):
            return False
        self.phase, self.told = "setup", False
        if self.waiting:
            self.finish(number, PENDING)
            return True
        request.result = "ok"
        if request.setup[:2] == b"\0\5":
            self.address = request.setup[2]
        self.finish(number)
        return True

    def move(self, number, pipe):
        """One packet of an endpoint."""
        queue = self.wants if number & 1 else self.sends
        if not queue.get(number) or number in self.stalls:
            return False
        if not self.d[ENABLED] >> number & 1 or not pipe.ready:
            if not self.fault and not self.fails_command:
                raise Violation("the host finds no endpoint")
            return False
        if pipe.stalled:
            self.stalls.add(number)
            return True
        if not pipe.active or pipe.ending or pipe.dead or not pipe.blocks:
            return False
        if pipe.toggle != self.toggles[number]:
            raise Violation("a packet would get lost")
        pipe.toggle = self.toggles[number] = pipe.toggle ^ 1
        block = pipe.blocks[0]
        if number & 1:
            packet = self.load(block, min(pipe.packet, block.left))
            self.got.setdefault(number, []).append(packet)
            self.wants[number] -= 1
            short, over = False, not block.left
        else:
            packet = queue[number].pop(0)
            self.store(block, packet)
            short = len(packet) < pipe.packet
            over = short or not block.left
        if over:
            pipe.blocks.pop(0)
            self.write_back(block)
            self.pipe_event(number, PROGRESS, 4 | short << 1)
        return True


NOTHING, BUS_RESET, DETACHED, ATTACHED, SUSPENDED, RESUMED, ASKED, DONE, CANCELLED, ENDED, BROKEN = range(11)
QUEUED, TOO_MANY, REFUSED = range(3)
BULK_IN, BULK_OUT, NEWS = (0x81, 2, 1024, 4, 0), (0x01, 2, 1024, 1, 0), (0x82, 3, 64, 1, 8)
CONFIGURE_1 = bytes((0, 9, 1, 0, 0, 0, 0, 0))


def pipe_of(address):
    return (address & 15) << 1 | address >> 7


def asks(kind, request, length, value=0):
    return bytes((kind, request, value & 0xff, value >> 8, 0, 0, length & 0xff, length >> 8))


class DeviceTest(UsbBoard):
    source, harness = "ArtLinks/Usb.c ArtLinks/UsbDevice.c", "usb_device.c"

    # The owner of the kit. It lends buffers and books every one that comes back.

    def board(self, fast=1, **settings):
        """A prepared controller without a driver."""
        names = ("core", "width", "extra", "ends", "fifo")
        device = DeviceHardware(**{name: settings.pop(name) for name in names if name in settings})
        device.fast = bool(fast)
        self.attach(device, **settings)
        self.lent, self.next = {}, 0xa00000000
        self.assertTrue(self.phy2() and (not fast or self.phy3()) and self.controller(fast))
        return device

    def begin(self, fast=1, **settings):
        device = self.board(fast, **settings)
        self.assertEqual(self.command("A", BUS >> 32, BUS & ONES), 1)
        self.assertEqual(self.ask("v", 1), 1)
        return device

    def command(self, op, *values):
        return self.call(op, *values)[0]

    def lend(self, key, data):
        address, self.next = self.next, self.next + 0x1001003
        self.device.buffers[address] = bytearray(data)
        self.lent.setdefault(key, []).append(address)
        return address

    def submit(self, endpoint, data, tag=7):
        """data is what to send, or how much to receive."""
        data = data if isinstance(data, bytes) else bytes(data)
        address = self.lend((endpoint, tag), data)
        result = self.command("q", endpoint, address >> 32, address & ONES, len(data), tag)
        if result != QUEUED:
            self.take_back((endpoint, tag), last=True)
        return result

    def take_back(self, key, last=False):
        address = self.lent[key].pop(-1 if last else 0)
        data = self.device.buffers.pop(address)
        self.assertFalse(self.device.uses(address, len(data)), "the controller still uses this buffer")
        return bytes(data)

    def take(self):
        kind, endpoint, speed, size, tag, *setup = self.call("T")
        data = b""
        if kind in (DONE, CANCELLED):
            data = self.take_back((endpoint, tag if endpoint & 15 else "control"))
            self.assertLessEqual(size, len(data))
            data = data[:size]
        return (kind, endpoint, tag, data) if kind in (DONE, CANCELLED) else \
            (kind, speed) if kind == ATTACHED else (kind, bytes(setup)) if kind == ASKED else \
            (kind, endpoint) if kind == ENDED else (kind,)

    def events(self, until=None):
        """Everything until nothing moves any more, or until an event of this kind."""
        found, quiet = [], 0
        for _ in range(9999):
            if quiet == 3:
                return found
            event = self.take()
            if event[0] != NOTHING:
                found.append(event)
                quiet = 0
                if event[0] in (until, BROKEN):
                    return found
                continue
            self.device.time += 1
            quiet = 0 if self.device.work() else quiet + 1
        self.fail("this never ends")

    def send(self, data, size=None):
        address = self.lend((0x80, "control"), data)
        if self.command("i", address >> 32, address & ONES, len(data) if size is None else size):
            return True
        self.take_back((0x80, "control"), last=True)
        return False

    def receive(self, size):
        address = self.lend((0, "control"), bytes(size))
        if self.command("g", address >> 32, address & ONES, size):
            return True
        self.take_back((0, "control"), last=True)
        return False

    def connect(self, speed=3):
        self.assertEqual(self.events(), [(BUS_RESET,), (ATTACHED, speed)])

    def enumerate(self, speed=3, endpoints=(BULK_IN, BULK_OUT)):
        """Up to SET_CONFIGURATION."""
        self.connect(speed)
        address = self.device.ask(asks(0, 5, 0, 9))
        self.assertEqual((self.events(), address.result, self.device.address), ([], "ok", 9))
        configure = self.device.ask(CONFIGURE_1)
        self.assertEqual(self.events(), [(ASKED, CONFIGURE_1)])
        for endpoint in endpoints:
            self.assertEqual(self.command("E", *endpoint), 1)
        self.assertEqual(self.command("y"), 1)
        self.assertEqual((self.events(), configure.result), ([], "ok"))

    def finish(self):
        """Stop. Afterwards nothing is in use, neither a buffer nor the shared memory."""
        self.assertEqual(self.command("X"), 1)
        self.assertTrue(self.device.halted and not any(pipe.active for pipe in self.device.pipes))
        found = self.events()
        self.assertEqual([key for key, values in self.lent.items() if values], [])
        self.device.memory = None
        self.assertEqual((self.take(), self.command("X"), self.command("R")), ((NOTHING,), 1, 1))
        return found

    # Control transfers

    def test_start_and_stop(self):
        for core in ((USB30, 0x5533330a), (USB31, V190), (USB32, V200)):
            for fast, speed in ((1, 3), (0, 2)):
                device = self.begin(fast, core=core)
                self.enumerate(speed, [] if fast else [(0x81, 2, 512, 1, 0)])
                self.assertEqual(self.finish(), [])
                # The same storage can be used again after the next start.
                device.memory = bytearray(b"\x5a" * SIZE)
                self.assertEqual((self.command("A", BUS >> 32, BUS & ONES), self.ask("C")), (0, 1))
                self.assertEqual((self.ask("c", fast), self.command("A", BUS >> 32, BUS & ONES)), (1, 1))
                self.assertEqual(self.ask("v", 1), 1)
                self.enumerate(speed, [])
                self.assertEqual(self.finish(), [])

    def test_speeds(self):
        """A host may be slower than the device."""
        for fast, host, speed in ((1, SUPER, 3), (1, HIGH, 2), (1, FULL, 1), (0, HIGH, 2), (0, FULL, 1)):
            device = self.begin(fast, host_speed=host)
            self.enumerate(speed, [(0x81, 2, 64, 1, 0)])
            # Only SuperSpeed has bursts.
            self.assertEqual(self.command("E", 0x01, 2, 64, 2, 0), speed == 3)
            device.wants[3] = 2
            self.assertEqual(self.submit(0x81, b"x" * 64), QUEUED)
            self.assertEqual(self.events(), [(DONE, 0x81, 7, b"x" * 64)])
            self.finish()

    def test_control_in(self):
        """The host gets exactly what was sent, and an empty packet where it could not know the end."""
        for speed, host, packet in ((3, SUPER, 512), (2, HIGH, 64)):
            device = self.begin(host_speed=host)
            self.connect(speed)
            for length, size in ((18, 18), (255, 18), (255, 0), (packet, packet), (3 * packet, packet),
                                 (3 * packet, 2 * packet), (3 * packet, 3 * packet), (0xffff, 2 * packet + 1),
                                 (1, 1)):
                data = bytes(i % 251 for i in range(size))
                setup = asks(0x80, 6, length, 0x100)
                request = device.ask(setup)
                self.assertEqual(self.events(), [(ASKED, setup)])
                self.assertFalse(self.send(bytes(length + 1)) or self.receive(length) or self.command("y"))
                self.assertTrue(self.send(data))
                self.assertFalse(self.send(data) or self.command("x"))
                self.assertEqual(self.events(), [(DONE, 0x80, 0, data)])
                self.assertEqual((request.got, request.result), (data, "ok"))
            self.finish()

    def test_control_out(self):
        for speed, host, packet in ((3, SUPER, 512), (2, HIGH, 64)):
            device = self.begin(host_speed=host)
            self.connect(speed)
            for length, sent in ((1, 1), (packet, packet), (packet + 7, packet + 7), (4 * packet, 4 * packet),
                                 (3 * packet, packet + 1), (100, 3)):
                for answer in "yx":
                    data = bytes(i % 249 for i in range(sent))
                    setup = asks(0x40, 1, length)
                    request = device.ask(setup, data)
                    self.assertEqual(self.events(), [(ASKED, setup)])
                    self.assertFalse(self.receive(length + 1) or self.receive(length - 1) or self.command("y") or
                                     self.send(b"") or self.command("i", 0, 0, 0))
                    self.assertTrue(self.receive(length))
                    self.assertEqual(self.events(), [(DONE, 0, 0, data)])
                    self.assertEqual(request.result, None)
                    self.assertEqual((self.command(answer), self.command(answer)), (1, 0))
                    self.assertEqual((self.events(), request.result), ([], "ok" if answer == "y" else "stall"))
            self.finish()

    def test_control_without_data(self):
        """The owner may answer before or after the host asks for the status."""
        for answer, result in (("y", "ok"), ("x", "stall")):
            device = self.begin()
            self.connect()
            for patient in (True, False):
                request = device.ask(CONFIGURE_1, patient=patient)
                self.assertEqual(self.events(), [(ASKED, CONFIGURE_1)])
                self.assertFalse(self.send(b"") or self.receive(0))
                self.assertEqual((self.command(answer), self.command(answer)), (1, 0))
                request.patient = True
                self.assertEqual((self.events(), request.result), ([], result))
            self.finish()

    def test_refused_requests(self):
        device = self.begin()
        self.connect()
        for setup in (asks(0x80, 6, 18, 0x300), asks(0x40, 1, 9), asks(0, 9, 0, 7)):
            request = device.ask(setup, bytes(9))
            self.assertEqual(self.events(), [(ASKED, setup)])
            self.assertEqual(self.command("x"), 1)
            self.assertEqual((self.events(), request.result), ([], "stall"))
        # An address that does not exist never reaches the owner.
        for setup in (asks(0, 5, 0, 128), asks(0, 5, 1, 3), bytes((0, 5, 3, 0, 1, 0, 0, 0))):
            request = device.ask(setup, b"1")
            self.assertEqual((self.events(), request.result), ([], "stall"))
        self.finish()

    def test_host_gives_up(self):
        """A new request ends the last one at any point. Its buffer comes back first."""
        second = asks(0x80, 6, 18, 0x200)
        for setup in (asks(0x80, 6, 1000, 0x100), asks(0x40, 1, 1000), CONFIGURE_1):
            for steps in range(8):
                device = self.begin()
                self.connect()
                first = device.ask(setup, bytes(1000), patient=False)
                self.assertEqual(self.events(), [(ASKED, setup)])
                if setup[0] & 0x80:
                    self.assertTrue(self.send(bytes(1000)))
                elif setup[0]:
                    self.assertTrue(self.receive(1000))
                else:
                    self.assertEqual(self.command("y"), 1)
                for _ in range(steps):
                    device.time += 1
                    device.work()
                last = device.ask(second)
                found = self.events(ASKED)
                if found[-1][0] != ASKED:      # received data wait for an answer
                    self.assertEqual([event[0] for event in found], [DONE])
                    self.assertEqual(self.command("y"), 1)
                    found = self.events(ASKED)
                self.assertEqual(found[-1], (ASKED, second))
                self.assertEqual(sum(map(len, self.lent.values())), 0)
                self.assertTrue(self.send(bytes(18)))
                self.assertEqual(self.events(), [(DONE, 0x80, 0, bytes(18))])
                self.assertEqual((first.result, last.result, last.got), ("given up", "ok", bytes(18)))
                self.finish()

    def test_host_gives_up_before_the_answer(self):
        """The answer is too late. Whatever it is, the next request follows."""
        for setup, answers in ((asks(0x80, 6, 9, 0x100), "ix"), (asks(0x40, 1, 9), "gx"), (CONFIGURE_1, "yx")):
            for answer in answers:
                device = self.begin()
                self.connect()
                device.ask(setup, bytes(9))
                self.assertEqual(self.events(), [(ASKED, setup)])
                last = device.ask(CONFIGURE_1)
                self.assertEqual(self.events(), [])
                if answer in "xy":
                    self.assertEqual(self.command(answer), 1)
                else:
                    self.assertTrue(self.send(bytes(9)) if answer == "i" else self.receive(9))
                found = self.events()
                self.assertEqual(found[-1], (ASKED, CONFIGURE_1))
                self.assertEqual([event[0] for event in found[:-1]], [] if answer in "xy" else [CANCELLED])
                self.assertEqual(self.command("y"), 1)
                self.assertEqual((self.events(), last.result), ([], "ok"))
                self.finish()

    def test_wrong_direction(self):
        """The host does not do what it has said."""
        for setup, early in ((asks(0x80, 6, 9, 0x100), 0), (asks(0x80, 6, 9, 0x100), 1), (asks(0x40, 1, 9), 0),
                             (asks(0x40, 1, 9), 1)):
            device = self.begin()
            self.connect()
            request = device.ask(setup, bytes(9), wrong=True)
            self.assertEqual(self.events(ASKED if early else None), [(ASKED, setup)])
            if early:
                self.assertTrue(self.send(bytes(9)) if setup[0] & 0x80 else self.receive(9))
                self.assertEqual([event[0] for event in self.events()], [CANCELLED])
            self.assertFalse(self.send(bytes(9)) or self.receive(9) or self.command("x"))
            self.assertEqual(request.result, "stall")
            request = device.ask(CONFIGURE_1)
            self.assertEqual((self.events(), self.command("y")), ([(ASKED, CONFIGURE_1)], 1))
            self.assertEqual((self.events(), request.result), ([], "ok"))
            self.finish()

    # Endpoints

    def test_bulk(self):
        device = self.begin()
        self.enumerate()
        data = bytes(i % 253 for i in range(5000))
        for size in (1, 1023, 1024, 1025, 4096, 5000, 0):
            device.wants[3] = size // 1024 + 1
            self.assertEqual(self.submit(0x81, data[:size]), QUEUED)
            if size and not size % 1024:
                self.assertEqual(self.submit(0x81, b"", 8), QUEUED)
            found = self.events()
            self.assertEqual(found, [(DONE, 0x81, 7, data[:size])] +
                             ([(DONE, 0x81, 8, b"")] if size and not size % 1024 else []))
            self.assertEqual((b"".join(device.got.pop(3)), device.wants[3]), (data[:size], 0))
        for size in (1, 1023, 1024, 1025, 4095, 4096, 0):
            packets = [data[at:min(at + 1024, size)] for at in range(0, size, 1024)] or [b""]
            device.sends[2] = packets
            self.assertEqual(self.submit(0x01, 4096), QUEUED)
            if size == 1024:    # a full packet does not end the request
                self.assertEqual(self.events(), [])
                device.sends[2] = [b"end"]
                self.assertEqual(self.events(), [(DONE, 0x01, 7, data[:1024] + b"end")])
            else:
                self.assertEqual(self.events(), [(DONE, 0x01, 7, data[:size])])
        self.finish()

    def test_queue(self):
        """Fourteen requests fit. They come back in their order, many times around the ring."""
        device = self.begin()
        self.enumerate()
        for endpoint, pipe in ((0x81, 3), (0x01, 2)):
            tags = iter(range(1000))
            data = {}
            expected = []
            for turn in range(9):
                while True:
                    tag = next(tags)
                    data[tag] = b"%04d" % tag if pipe == 3 else bytes(1024)
                    result = self.submit(endpoint, data[tag], tag)
                    if result != QUEUED:
                        break
                    expected.append(tag)
                self.assertEqual((result, len(expected)), (TOO_MANY, 14))
                self.assertEqual(self.submit(endpoint, data[tag], tag), TOO_MANY)
                number = turn + 1
                if pipe == 3:
                    device.wants[3] = number
                else:
                    device.sends[2] = [b"%04d" % tag for tag in expected[:number]]
                found = self.events()
                self.assertEqual(found, [(DONE, endpoint, tag, b"%04d" % tag) for tag in expected[:number]])
                if pipe == 3:
                    self.assertEqual(device.got.pop(3), [b"%04d" % tag for tag in expected[:number]])
                del expected[:number]
            self.assertEqual(self.command("k", endpoint), 1)
            self.assertEqual(self.events(), [(CANCELLED, endpoint, tag, b"") for tag in expected] + [(ENDED, endpoint)])
        self.assertEqual(self.finish(), [])

    def test_cancel(self):
        """Before, within and after the requests. Every buffer comes back once, then the endpoint is free."""
        for endpoint, pipe in ((0x81, 3), (0x01, 2)):
            for packets in range(7):
                for late in (2, 300):
                    device = self.begin(latency=2)
                    self.enumerate()
                    for tag in range(3):
                        self.assertEqual(self.submit(endpoint, b"x" * 2048, tag), QUEUED)
                    device.wants[3] = packets
                    device.sends[2] = [b"x" * 1024] * packets
                    for _ in range(packets + 1):
                        device.work()
                    device.latency = late
                    self.assertEqual((self.command("k", endpoint), self.command("k", endpoint)), (1, 1))
                    self.assertEqual(self.submit(endpoint, b"x" * 2048, 9), REFUSED)
                    self.assertEqual((self.command("D", endpoint), self.command("h", endpoint, 1)), (0, 0))
                    device.latency = 2
                    found = self.events()
                    self.assertEqual(found.pop(), (ENDED, endpoint))
                    self.assertEqual([event[2] for event in found], [0, 1, 2])
                    self.assertEqual([event[0] for event in found],
                                     [DONE] * (packets // 2) + [CANCELLED] * (3 - packets // 2))
                    self.assertEqual(b"".join(event[3] for event in found), b"x" * 1024 * packets)
                    # It goes on with the next request, or it can be closed.
                    device.wants[3], device.sends[2] = 1, [b"y"]
                    self.assertEqual(self.submit(endpoint, b"y" if pipe == 3 else 1024, 4), QUEUED)
                    self.assertEqual(self.events(), [(DONE, endpoint, 4, b"y")])
                    self.assertEqual((self.command("k", endpoint), self.events()), (1, [(ENDED, endpoint)]))
                    self.assertEqual((self.command("k", endpoint), self.events()), (1, [(ENDED, endpoint)]))
                    self.assertEqual(self.command("D", endpoint), 1)
                    self.assertEqual((self.submit(endpoint, b"y"), self.command("k", endpoint)), (REFUSED, 0))
                    self.assertEqual(self.finish(), [])

    def test_cancel_during_a_control_transfer(self):
        """A setup packet that nobody has read holds up the end. So that is never asked for."""
        for stage in range(4):
            device = self.begin()
            self.enumerate()
            self.assertEqual(self.submit(0x01, 1024), QUEUED)
            setup = asks(0x80, 6, 2000, 0x100)
            device.ask(setup, patient=False)
            if stage:
                self.assertEqual(self.events(), [(ASKED, setup)])
            if stage > 1:
                self.assertTrue(self.send(bytes(2000)))
            if stage > 2:
                self.assertEqual(self.events(), [(DONE, 0x80, 0, bytes(2000))])
            self.assertEqual(self.command("k", 0x01), 1)
            ended = [(CANCELLED, 0x01, 7, b""), (ENDED, 0x01)]
            if stage < 2:
                found = self.events()
                self.assertEqual([event for event in found if event[0] != ASKED], ended)
            else:
                self.assertFalse(device.pipes[2].ending)
                last = device.ask(CONFIGURE_1)
                found = self.events()
                self.assertEqual([event for event in found if event[1] == 0x01], ended)
                self.assertIn((ASKED, CONFIGURE_1), found)
                self.assertEqual(self.command("y"), 1)
                self.assertEqual((self.events(), last.result), ([], "ok"))
            self.assertEqual(self.finish(), [])

    def test_halt(self):
        device = self.begin()
        self.enumerate()
        for endpoint, pipe in ((0x81, 3), (0x01, 2)):
            for _ in range(2):
                self.assertEqual(self.submit(endpoint, b"1" * 1024), QUEUED)
                self.assertEqual((self.command("h", endpoint, 1), self.command("k", endpoint)), (0, 1))
                self.assertEqual(self.events(), [(CANCELLED, endpoint, 7, b""), (ENDED, endpoint)])
                self.assertEqual(self.command("h", endpoint, 1), 1)
                (device.wants if pipe == 3 else device.sends)[pipe] = 1 if pipe == 3 else [b"2" * 1024]
                # A request waits until the host has cleared the halt.
                self.assertEqual(self.submit(endpoint, b"2" * 1024), QUEUED)
                self.assertEqual((self.events(), device.stalls), ([], {pipe}))
                self.assertEqual(self.command("h", endpoint, 0), 1)
                device.stalls.clear()
                device.toggles[pipe] = 0
                self.assertEqual(self.events(), [(DONE, endpoint, 7, b"2" * 1024)])
                self.assertEqual((self.command("k", endpoint), self.events()), (1, [(ENDED, endpoint)]))
            # Closing ends the halt as well.
            self.assertEqual((self.command("h", endpoint, 1), self.command("D", endpoint)), (1, 1))
            self.assertFalse(device.pipes[pipe].stalled)
        self.finish()

    def test_endpoints(self):
        """What the controller does not have or cannot buffer is refused without a command."""
        for settings in ({}, {"core": (USB32, V200), "extra": 1, "width": 0, "fifo": 0x100}):
            device = self.begin(ends=(5, 4), **settings)
            self.assertEqual(self.command("E", *BULK_IN), 0)     # no host yet
            self.enumerate(endpoints=())
            commands = device.commands
            for bad in ((0x80, 2, 512, 1, 0), (0, 2, 512, 1, 0), (0x84, 2, 512, 1, 0), (0x05, 2, 512, 1, 0),
                        (0x91, 2, 512, 1, 0), (0x81, 0, 512, 1, 0), (0x81, 1, 512, 1, 0), (0x81, 4, 512, 1, 0),
                        (0x81, 2, 0, 1, 0), (0x81, 2, 1025, 1, 0), (0x81, 2, 512, 0, 0), (0x81, 2, 512, 17, 0)):
                self.assertEqual(self.command("E", *bad), 0, bad)
            device.fifo = 0x1f
            self.assertEqual(self.command("E", *BULK_IN), 0)
            device.fifo = 0x80 if device.width == 64 else 0x100
            self.assertEqual(device.commands, commands)
            for good in (BULK_IN, NEWS, (0x83, 2, 512, 16, 0), (0x04, 2, 1024, 1, 0), (0x01, 3, 8, 1, 255)):
                self.assertEqual((self.command("E", *good), self.command("E", *good)), (1, 0), good)
            self.assertEqual([device.pipes[i].interval for i in (3, 5, 7, 8, 2)], [0, 7, 0, 0, 13])
            self.assertEqual([device.pipes[i].burst for i in (3, 5, 7, 8, 2)], [4, 1, 16, 1, 1])
            self.assertEqual(device.d[ENABLED], 3 | 1 << 3 | 1 << 5 | 1 << 7 | 1 << 8 | 1 << 2)
            # Nothing that does not fit reaches the controller.
            for endpoint, size in ((0x02, 512), (0x81, 1 << 24), (0x01, 7), (0x01, 0), (0x80, 8), (0x00, 8)):
                self.assertEqual(self.command("q", endpoint, 0xa, 0, size, 1), REFUSED)
            self.assertEqual(self.command("q", 0x81, ONES, ONES, 1, 1), REFUSED)
            self.assertEqual((self.command("k", 0), self.command("h", 0x80, 1), self.command("D", 0x02)), (0, 0, 0))
            self.finish()

    def test_configure_again(self):
        """Another configuration uses the resources of the last one again."""
        device = self.begin()
        self.enumerate()
        for endpoints in ((BULK_IN, NEWS), (BULK_OUT,), (BULK_IN, BULK_OUT, NEWS)):
            for address in (0x81, 0x01, 0x82):
                self.command("D", address)
            self.assertEqual(device.d[ENABLED], 3)
            for endpoint in endpoints:
                self.assertEqual(self.command("E", *endpoint), 1)
        # Or one of them comes back while the others stay.
        self.assertEqual((self.command("D", 0x81), self.command("E", *BULK_IN)), (1, 1))
        device.wants[3] = 1
        self.assertEqual(self.submit(0x81, b"1"), QUEUED)
        self.assertEqual(self.events(), [(DONE, 0x81, 7, b"1")])
        self.finish()

    # The bus

    def busy(self, fast=1, **settings):
        """Traffic everywhere: two endpoints and a control transfer, each half done."""
        device = self.begin(fast, **settings)
        self.enumerate(3 if fast else 2, (BULK_IN, BULK_OUT, NEWS) if fast else
                       ((0x81, 2, 512, 1, 0), (0x01, 2, 512, 1, 0), NEWS))
        for tag in range(3):
            self.assertEqual(self.submit(0x81, b"i" * 2048, tag), QUEUED)
            self.assertEqual(self.submit(0x01, 2048, tag), QUEUED)
        setup = asks(0x80, 6, 4000, 0x100)
        device.ask(setup)
        self.assertEqual(self.events(), [(ASKED, setup)])
        self.assertTrue(self.send(bytes(4000)))
        device.wants[3], device.sends[2] = 5, [b"o" * (1024 if fast else 512)] * 5
        for _ in range(4):
            device.time += 1
            device.work()
        return device

    def all_back(self, found):
        """Every request of busy() has come back once and in its order."""
        self.assertEqual(sum(map(len, self.lent.values())), 0)
        for endpoint in (0x81, 0x01):
            self.assertEqual([event[2] for event in found if event[0] in (DONE, CANCELLED) and event[1] == endpoint],
                             [0, 1, 2])
        self.assertEqual(len([event for event in found if event[0] in (DONE, CANCELLED) and event[1] == 0x80]), 1)

    def test_unplug(self):
        for fast in (1, 0):
            device = self.busy(fast)
            self.assertEqual(self.ask("v", 0), 1)
            found = self.events()
            self.assertEqual(found[-1], (DETACHED,))
            self.assertEqual([event[0] for event in found].count(DETACHED), 1)
            self.all_back(found[:-1])
            self.assertEqual((device.d[ENABLED], self.submit(0x81, b"1"), self.command("E", *NEWS)), (3, REFUSED, 0))
            # Another host finds the device as the first one did.
            self.assertEqual(self.ask("v", 1), 1)
            self.enumerate(3 if fast else 2, [(0x81, 2, 512, 1, 0)])
            device.wants[3] = 1
            self.assertEqual(self.submit(0x81, b"1"), QUEUED)
            self.assertEqual(self.events(), [(DONE, 0x81, 7, b"1")])
            self.finish()

    def test_bus_reset(self):
        """It ends everything, also a halt, and the owner hears of it after the last buffer."""
        for halted in (False, True):
            device = self.busy()
            if halted:
                self.assertEqual(self.command("h", 0x82, 1), 1)
            device.connect()
            found = self.events()
            self.assertEqual(found[-2:], [(BUS_RESET,), (ATTACHED, 3)])
            self.all_back(found[:-2])
            self.assertFalse(device.pipes[5].stalled)
            self.assertEqual((device.d[ENABLED], device.d[CONFIG] >> 3 & 0x7f), (3, 0))
            self.assertEqual((self.submit(0x81, b"1"), self.command("k", 0x81)), (REFUSED, 0))
            setup = asks(0x80, 6, 18, 0x100)
            request = device.ask(setup)
            self.assertEqual((self.events(), self.send(bytes(18))), ([(ASKED, setup)], True))
            self.assertEqual((self.events(), request.got), ([(DONE, 0x80, 0, bytes(18))], bytes(18)))
            self.finish()

    def test_two_resets(self):
        """The second one comes before the owner has asked for the first."""
        device = self.busy()
        device.connect()
        device.connect()
        found = self.events()
        self.assertEqual(found[-1], (ATTACHED, 3))
        self.all_back([event for event in found if event[0] in (DONE, CANCELLED)])
        self.finish()

    def test_sleep(self):
        """Nothing starts while the bus sleeps. What was queued starts afterwards."""
        device = self.begin()
        self.enumerate()
        for endpoint in (0x81, 0x01):
            self.assertEqual(self.submit(endpoint, b"1" * 1024, 1), QUEUED)
        self.assertEqual((self.command("k", 0x81), self.events()),
                         (1, [(CANCELLED, 0x81, 1, b""), (ENDED, 0x81)]))
        device.sleep(True)
        self.assertEqual(self.events(), [(SUSPENDED,)])
        for endpoint in (0x81, 0x01):
            self.assertEqual(self.submit(endpoint, b"2" * 1024, 2), QUEUED)
        self.assertEqual(self.events(), [])
        device.sleep(False)
        device.wants[3], device.sends[2] = 1, [b"1" * 1024, b"2" * 1024]
        found = self.events()
        self.assertEqual(found[0], (RESUMED,))
        self.assertEqual(sorted(found[1:]), [(DONE, 0x01, 1, b"1" * 1024), (DONE, 0x01, 2, b"2" * 1024),
                                             (DONE, 0x81, 2, b"2" * 1024)])
        # A control transfer does not survive it.
        setup = asks(0x80, 6, 18, 0x100)
        device.ask(setup)
        self.assertEqual(self.events(), [(ASKED, setup)])
        device.sleep(True)
        self.assertEqual(self.events(), [(SUSPENDED,)])
        self.assertFalse(self.send(bytes(18)) or self.command("x"))
        device.sleep(False)
        self.assertEqual(self.events(), [(RESUMED,)])
        self.assertFalse(self.send(bytes(18)))
        request = device.ask(CONFIGURE_1)
        self.assertEqual((self.events(), self.command("y")), ([(ASKED, CONFIGURE_1)], 1))
        self.assertEqual((self.events(), request.result), ([], "ok"))
        # Queued requests come back when they are cancelled or the device stops during the sleep.
        self.assertEqual((self.command("k", 0x81), self.events()), (1, [(ENDED, 0x81)]))
        device.sleep(True)
        self.assertEqual(self.events(), [(SUSPENDED,)])
        self.assertEqual(self.submit(0x81, b"3"), QUEUED)
        self.assertEqual((self.command("k", 0x81), self.events()),
                         (1, [(CANCELLED, 0x81, 7, b""), (ENDED, 0x81)]))
        self.assertEqual(self.submit(0x81, b"3"), QUEUED)
        self.assertEqual(self.finish(), [(CANCELLED, 0x81, 7, b"")])

    def test_interrupt(self):
        device = self.begin()
        self.assertTrue(device.count and not device.interrupt())
        self.assertEqual(self.command("I", 1), 1)
        self.assertTrue(device.interrupt())
        self.connect()
        self.assertFalse(device.interrupt())
        device.ask(CONFIGURE_1)
        device.work()
        self.assertTrue(device.interrupt())
        self.assertEqual(self.command("I", 0), 1)
        self.assertFalse(device.interrupt())
        self.finish()
        self.assertEqual(self.command("I", 1), 0)

    def test_lost_events(self):
        """Without all reports nobody knows who has which buffer. Only stopping helps."""
        device = self.busy()
        for _ in range(0x400):
            device.event(1 | FRAME << 8)
        found = self.events()
        self.assertEqual(found.pop(), (BROKEN,))
        self.assertEqual((self.take(), self.submit(0x81, b"1"), self.command("k", 0x81), self.command("I", 1)),
                         ((BROKEN,), REFUSED, 0, 0))
        self.all_back(found + self.finish())

    def test_senseless_events(self):
        """Reports that do not fit change nothing. One that is empty cannot be a report."""
        device = self.busy()
        found = self.events()
        for value in (1 | 3 << 8, 1 | 9 << 8, 3, 0x41, 2 << 1 | 4 << 6, 31 << 1 | 2 << 6,
                      9 << 1 | COMMAND_DONE << 6 | END << 24, 2 << 1 | COMMAND_DONE << 6 | UPDATE << 24,
                      1 << 1 | COMPLETE << 6, 2 << 1 | COMPLETE << 6):
            device.event(value)
        self.assertEqual(self.events(), [])
        device.wants[3], device.sends[2] = 1, [b"o" * 1024]
        found += self.events()
        device.event(0)
        self.assertEqual(self.events(), [(BROKEN,)])
        self.all_back(found + self.finish())

    # Stopping

    def test_stop_returns_everything(self):
        for fast in (1, 0):
            for steps in range(6):
                device = self.busy(fast)
                for _ in range(steps):
                    device.work()
                self.all_back(self.finish())

    def test_stop_with_slow_ends(self):
        """The controller halts even if the end of a transfer never comes."""
        device = self.busy()
        device.latency = 10 ** 9
        self.assertEqual(self.command("X"), 1)
        self.assertLess(device.time, 400000)
        self.all_back(self.events())

    def test_stop_that_does_not_halt(self):
        """Every buffer stays lent until the controller has halted or was reset."""
        for way in ("X", "C", "o"):
            device = self.busy()
            before = self.events()
            device.halt_ms, device.latency, started = None, 10 ** 9, device.time
            self.assertEqual((self.command("X"), self.command("R")), (0, 0))
            self.assertLess(device.time - started, 300000)
            self.assertEqual((self.take(), self.submit(0x81, b"1")), ((BROKEN,), REFUSED))
            self.assertTrue(device.uses(self.lent[0x01, 2][0], 1))
            device.halt_ms = 3
            if way == "o":       # the board resets the controller
                device.reset_core()
                self.assertEqual(self.ask("O"), 1)
                self.assertEqual(self.command("R"), 1)
            else:
                self.assertEqual(self.command(way), 1)
                self.assertEqual(self.command("X"), 1)
            self.all_back(before + self.events())
            self.assertEqual(self.take(), (NOTHING,))

    def test_lost_controller(self):
        """Somebody else has stopped it. That shows, and everything can be returned."""
        self.busy()
        self.assertEqual((self.command("R"), self.ask("C")), (0, 1))
        self.assertEqual((self.submit(0x81, b"1"), self.take()), (REFUSED, (BROKEN,)))
        self.assertEqual(self.command("X"), 1)
        self.all_back(self.events())

    def test_start_is_refused(self):
        device = self.board()
        accesses = device.accesses
        self.assertEqual((self.command("A", 0, 0x1800), self.command("A", ONES, 0xfffff000)), (0, 0))
        self.assertEqual(device.accesses, accesses)
        self.assertEqual((self.command("A", BUS >> 32, BUS & ONES), self.command("A", BUS >> 32, BUS & ONES)), (1, 0))
        self.finish()
        for settings in ({"core": (USB30, 0x5533240a)}, {"width": 0}, {"ends": (0, 3)}, {"ends": (3, 0)}):
            device = self.board(**settings)
            self.assertEqual(self.command("A", BUS >> 32, BUS & ONES), 0)
            self.assertEqual((device.commands, device.halted, self.take()), (0, True, (BROKEN,)))
            self.finish()

    def test_commands_fail(self):
        """Each command in turn."""
        last = 0
        for number in range(1, 200):
            device = self.board(fails_command=number)
            found = self.session()
            self.assertEqual((BROKEN,) in found, number <= device.commands)
            self.assertEqual(self.command("X"), 1)
            self.assertEqual(sum(map(len, self.lent.values())) - len(self.events()), 0)
            last = number
            if number > device.commands:
                break
        self.assertGreater(last, 20)

    # Damage

    def session(self):
        """A little of everything, for an owner that goes on whatever happens."""
        device, found = self.device, []
        if not self.command("A", BUS >> 32, BUS & ONES):
            return [(BROKEN,)]
        self.ask_twice("v", 1)
        found += self.events()
        setup = asks(0x80, 6, 18, 0x100)
        for request in (asks(0, 5, 0, 9), setup, CONFIGURE_1):
            device.ask(request)
            found += self.events()
            if request == setup:
                self.send(bytes(18))
            elif request == CONFIGURE_1:
                self.command("E", *BULK_IN)
                self.command("E", *BULK_OUT)
                self.command("y")
            found += self.events()
        for tag in range(2):
            self.submit(0x81, b"i" * 1500, tag)
            self.submit(0x01, 1024, tag)
        device.wants[3], device.sends[2] = 3, [b"o"]
        found += self.events()
        self.command("k", 0x01)
        found += self.events()
        self.command("h", 0x01, 1)
        self.command("h", 0x01, 0)
        return found + self.events()

    def ask_twice(self, op, *values):
        return self.command(op, *values) or self.command(op, *values)

    def test_damage(self):
        """One access fails, or all from there on. Everything still comes back once, and only when it is free."""
        device = self.board()
        start = device.accesses
        self.session()
        session = device.accesses
        self.finish()
        total = device.accesses
        self.assertGreater(session - start, 100)
        for stays_dead in (False, True):
            for fault in range(start + 1, total + 1, 1 if not stays_dead else 7):
                device = self.board(fault=fault, stays_dead=stays_dead)
                self.session()
                if not (self.command("X") or self.command("X")):
                    self.assertTrue(stays_dead)
                    self.assertEqual(self.command("R"), 0)
                    device.fault, device.dead = None, False
                    if fault & 1:
                        device.reset_core()
                        self.assertEqual(self.ask("O"), 1)
                        self.assertEqual(self.command("R"), 1)
                    else:
                        self.assertEqual((self.command("X"), device.halted), (1, True))
                device.fault = None
                self.assertNotIn((BROKEN,), self.events())
                self.assertEqual(sum(map(len, self.lent.values())), 0)
                self.assertTrue(device.halted)
                device.memory = None
                self.assertEqual(self.take(), (NOTHING,))


if __name__ == "__main__":
    unittest.main()
