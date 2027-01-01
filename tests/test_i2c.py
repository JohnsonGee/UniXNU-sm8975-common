# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the I2C kit against a simulated serial engine with devices on its bus."""
import random
import unittest

from bridge import ONES, Bridge, Violation

POLLS, DEPTH, SELECT = 6, 16, 2
OK, ARGUMENT, CLOSED, PROTOCOL, NO_FIFO, BUSY, NACK, BUS, TIMEOUT = range(9)
STATE, DMA_MODE, WRITE_BYTES, READ_BYTES = 0x40, 0x258, 0x26c, 0x270
COMMAND, CONTROL, EVENTS, CLEAR, TX, RX, TX_STATE, RX_STATE = 0x600, 0x604, 0x610, 0x618, 0x700, 0x780, 0x800, 0x804
DONE, ABORTED, NO_ACK = 1 << 0, 1 << 5, 1 << 10
# Overrun, illegal and failed command, the engine's own error, bus protocol and arbitration
ERRORS = (1 << 1, 1 << 2, 1 << 3, 1 << 9, 1 << 12, 1 << 13)
# What every command needs. The timing is the 400 kHz row of the vendor table.
SETUP = {0x24: 0x7f, 0x48: 2 << 4 | 1, 0x7c: SELECT, 0x254: 0, 0x260: 0x7f8fe, 0x264: 0xffefe, 0x284: 0x7f8fe,
         0x288: 0xffefe, 0x278: 5 << 20 | 11 << 10 | 22, 0x614: DONE | ABORTED | NO_ACK | sum(ERRORS),
         0x80c: 0, 0x810: DEPTH - 1, 0x814: DEPTH, 0xe18: 0, 0xe1c: 0}
MASKED = {0x28: 0x7f, DMA_MODE: 0, 0xe30: 0xf}   # other bits must keep their value
STALE = 0x5a5a5a00


class Device:
    """A register file. The first byte written selects the register."""

    def __init__(self):
        self.registers = bytearray(range(256))
        self.pointer = 0
        self.absent = 0        # transfers that it does not acknowledge
        self.refuses = None    # number of the byte that it does not acknowledge


class Engine:
    def __init__(self):
        self.registers = {**dict.fromkeys(SETUP, STALE), 0x28: STALE, DMA_MODE: STALE | 1, 0xe30: STALE,
                          0x64: 0, 0x68: 3 << 8 | 5, 0xe24: 32 << 24 | DEPTH << 16 | 0x55}
        self.devices = {0x34: Device(), 0x36: Device(), 0x5a: Device()}
        self.wire = []           # what the devices saw
        self.active = self.foreign = False
        self.events = 0
        self.tx, self.rx = [], []
        self.latency = 1         # ticks per word and until the end
        self.late = 0            # ticks between an error and the end of its command
        self.error = 0           # reported by the next command
        self.short = False       # the next command ends without moving data
        self.surplus = 0         # words that the next read delivers in excess
        self.hangs = False
        self.abort = 0           # ticks until an abort works, or None
        self.silent = False      # it is never reported
        self.aborting = None
        self.fullest = 0         # most words in the write FIFO
        self.leftover = False    # a refused write keeps its words until an abort
        self.reset = self.dead = False
        self.accesses, self.writes = 0, 0
        self.dies = self.bad_read = None   # number of the access
        self.lost_at = None

    def lost(self):
        self.accesses += 1
        self.dead |= self.accesses == self.dies
        return self.dead

    def read(self, offset):
        if self.lost():
            return ONES
        if self.accesses == self.bad_read:
            self.lost_at = offset
            return ONES
        if offset == STATE:
            return 0x1000 | self.active
        if offset == EVENTS:
            return self.events
        if offset == TX_STATE:
            return 1 << 28 | len(self.tx)
        if offset == RX_STATE:
            return 7 << 25 | len(self.rx)
        if offset == RX:
            if not self.rx:
                raise Violation("read of an empty FIFO")
            return self.rx.pop(0)
        if offset in self.registers:
            return self.registers[offset]
        raise Violation(f"read of {offset:#x}")

    def write(self, offset, value):
        if self.lost():
            return
        self.writes += 1
        if self.foreign:
            raise Violation("the engine of somebody else was changed")
        if offset == TX:
            if (not self.active or self.reading or self.events or len(self.tx) == DEPTH or
                    4*self.pushed >= self.length):
                raise Violation("unexpected data")
            self.pushed += 1
            self.tx.append(value)
            self.fullest = max(self.fullest, len(self.tx))
        elif offset == CLEAR:
            self.events &= ~value
        elif offset == CONTROL:
            if value != 2 or not (self.active or self.tx or self.rx or self.bad_read):
                raise Violation("unexpected control")
            self.aborting = self.abort
            self.end_abort()
        elif self.active:
            raise Violation(f"write to {offset:#x} during a command")
        elif offset == COMMAND:
            self.start(value)
        elif offset == 0x20:
            if value != 1:
                raise Violation("reset")
            self.reset = True
        elif offset in SETUP or offset in MASKED or offset in (WRITE_BYTES, READ_BYTES):
            if offset in MASKED and value & ~0x7f != STALE:
                raise Violation(f"foreign bits of {offset:#x}")
            self.registers[offset] = value
        else:
            raise Violation(f"write to {offset:#x}")

    def start(self, value):
        for offset, wanted in SETUP.items():
            if self.registers[offset] != wanted:
                raise Violation(f"{offset:#x} is {self.registers[offset]:#x}")
        for offset, wanted in MASKED.items():
            if self.registers[offset] != STALE | wanted:
                raise Violation(f"{offset:#x} is {self.registers[offset]:#x}")
        if not self.reset or self.events or self.tx or self.rx or value >> 27 not in (1, 2) or value & 0x7ff01fb:
            raise Violation(f"command {value:#x}")
        self.reading = value >> 27 == 2
        self.keep = bool(value & 4)
        self.address = value >> 9 & 0x7f
        self.length = self.registers[READ_BYTES if self.reading else WRITE_BYTES]
        self.moved = self.pushed = 0
        self.ending = None
        self.active = True
        self.wait = self.latency
        self.wire.append(("read" if self.reading else "write", self.address))
        device = self.devices.get(self.address)
        if device is None or device.absent:
            if device:
                device.absent -= 1
            self.fail(NO_ACK)
        elif self.error:
            self.fail(self.error)
            self.error = 0
        elif self.short:
            self.short = False
            self.ending = self.latency

    def fail(self, event):
        self.events |= event
        self.ending = self.late + 1

    def finish(self):
        if self.reading:
            self.rx.extend([ONES]*self.surplus)
            self.surplus = 0
        self.events |= DONE
        self.active = False
        if not self.leftover:
            self.tx.clear()
        if not self.keep or self.events & ~DONE:
            self.wire.append("stop")

    def end_abort(self):
        if self.aborting == 0:
            self.active = False
            self.tx.clear()
            self.events |= 0 if self.silent else ABORTED
        self.aborting = self.aborting - 1 if self.aborting else None

    def tick(self):
        self.end_abort()
        if not self.active or self.hangs or self.foreign:
            return
        if self.ending is not None:
            self.ending -= 1
            if self.ending <= 0:
                self.finish()
            return
        self.wait -= 1
        if self.wait > 0:
            return
        self.wait = self.latency
        device = self.devices[self.address]
        if self.moved == self.length:
            return self.finish()
        count = min(4, self.length - self.moved)
        if self.reading:
            if len(self.rx) == DEPTH:
                return
            data = [device.registers[(device.pointer + i) & 255] for i in range(count)]
            device.pointer = device.pointer + count & 255
            self.rx.append(int.from_bytes(bytes(data), "little") | 0xa5a5a5a5 << 8*count & ONES)
        else:
            if not self.tx:
                return
            data = self.tx.pop(0).to_bytes(4, "little")[:count]
            for i, byte in enumerate(data, self.moved):
                if i == device.refuses:
                    device.refuses = None
                    return self.fail(NO_ACK)
                if i:
                    device.registers[device.pointer] = byte
                    device.pointer = device.pointer + 1 & 255
                else:
                    device.pointer = byte
        self.moved += count
        if self.moved == self.length and self.latency == 1:
            self.finish()


class I2c(Bridge):
    source, harness = "ArtLinks/I2c.c", "i2c.c"

    def connect(self):
        """One process serves many engines, each with a new instance of the kit."""
        if not self.kit:
            return self.start(Engine())
        self.device = Engine()
        self.call("z", 0, 0)
        return self.device

    def attach(self, **settings):
        engine = self.connect()
        for name, value in settings.items():
            getattr(engine, name)
            setattr(engine, name, value)
        self.assertEqual(self.open(), OK)
        self.assertEqual(engine.wire, [])
        return engine

    def open(self, select=SELECT):
        return self.call("o", POLLS, select)[0]

    def transfer(self, address, out=(), count=0):
        status, *data = self.call("t", address, len(out), count, *out)
        return status, bytes(data)

    def works(self, engine):
        """Every device gets exactly the bytes that are meant for it."""
        for address, device in engine.devices.items():
            engine.wire.clear()
            self.assertEqual(self.transfer(address, [0x57], 2), (OK, bytes(device.registers[0x57:0x59])))
            self.assertEqual(engine.wire, [("write", address), ("read", address), "stop"])

    def test_refused_engines(self):
        settings = [({0x68: proto << 8 | 3}, PROTOCOL) for proto in (0, 1, 2, 4, 9, 0xff)]
        settings += [({0xe24: 16 << 24 | DEPTH << 16}, PROTOCOL), ({0xe24: 32 << 24}, PROTOCOL),
                     ({0x68: ONES}, PROTOCOL), ({0xe24: ONES}, PROTOCOL), ({0x64: 1}, NO_FIFO), ({0x64: 3}, NO_FIFO)]
        for registers, expected in settings:
            engine = self.connect()
            engine.registers.update(registers)
            self.assertEqual((self.open(), engine.writes), (expected, 0), registers)
            self.assertEqual(self.transfer(0x34, [3], 2)[0], CLOSED)
        # DMA alone may be refused. That does not concern the FIFO.
        engine = self.connect()
        engine.registers[0x64] = 2
        self.assertEqual(self.open(), OK)
        self.works(engine)

    def test_engine_of_somebody_else(self):
        engine = self.connect()
        engine.active = engine.foreign = True
        self.assertEqual((self.open(), engine.writes), (BUSY, 0))
        engine = self.attach()
        engine.active = engine.foreign = True
        writes = engine.writes
        self.assertEqual((self.transfer(0x34, [3], 2)[0], engine.writes), (BUSY, writes))
        engine.active = engine.foreign = False
        self.works(engine)
        for fifo in (engine.tx, engine.rx):
            fifo.append(1)
            self.assertEqual(self.transfer(0x34, [3], 2)[0], BUSY)
            self.assertEqual(self.open(), BUSY)
            self.assertEqual(self.transfer(0x34, [3], 2)[0], CLOSED)
            fifo.clear()
            self.assertEqual(self.open(), OK)
        self.works(engine)

    def test_limits(self):
        for select in range(8):
            engine = self.connect()
            self.assertEqual((self.open(select), engine.registers[0x7c]), (OK, select))
        engine = self.attach()
        for address in (0x08, 0x77):
            self.assertEqual(self.transfer(address, [3], 2)[0], NACK)
            self.assertEqual(engine.wire[-2:], [("write", address), "stop"])

    def test_settings_that_do_not_stick(self):
        for register in (DMA_MODE, 0x48):
            engine = self.connect()
            original = engine.write
            engine.write = lambda at, value: at == register or original(at, value)
            self.assertEqual(self.open(), PROTOCOL)
            self.assertEqual(self.transfer(0x34, [3], 2)[0], CLOSED)

    def test_every_length(self):
        rng = random.Random(400)
        for latency in (1, 2):
            engine = self.attach(latency=latency)
            for count in (*range(1, 14), 4*DEPTH - 1, 4*DEPTH, 4*DEPTH + 1, 8*DEPTH + 3, 255):
                device, engine.wire[:] = engine.devices[0x5a], []
                data = [rng.randrange(256) for _ in range(count)]
                self.assertEqual(self.transfer(0x5a, [7, *data]), (OK, b""))
                self.assertEqual(engine.wire, [("write", 0x5a), "stop"])
                self.assertEqual([device.registers[7 + i & 255] for i in range(count)], data)
                self.assertEqual(self.transfer(0x5a, [7], count), (OK, bytes(data)))
                self.assertEqual(engine.wire[2:], [("write", 0x5a), ("read", 0x5a), "stop"])
                device.pointer = 7
                self.assertEqual(self.transfer(0x5a, count=count), (OK, bytes(data)))
                self.assertEqual(engine.wire[5:], [("read", 0x5a), "stop"])
            # A write keeps the FIFO as full as possible.
            self.assertEqual(engine.fullest, DEPTH)
            self.assertEqual(self.transfer(0x5a, [1, 2, 3, 4], 5), (OK, bytes(device.registers[4:9])))

    def test_missing_answers(self):
        for late in (0, 1, POLLS - 2):
            for leftover in (False, True):
                engine = self.attach(late=late, leftover=leftover)
                self.assertEqual(self.transfer(0x35, [3], 2)[0], NACK)
                self.assertEqual(engine.wire, [("write", 0x35), "stop"])
                self.works(engine)
                self.assertEqual(self.transfer(0x35, count=2)[0], NACK)
                self.works(engine)
                # The device refuses its read address after it took the register number.
                engine.devices[0x34].absent = 0
                original = engine.start
                def start(value):
                    engine.devices[0x34].absent = int(value >> 27 == 2)
                    original(value)
                engine.start = start
                self.assertEqual(self.transfer(0x34, [3], 2)[0], NACK)
                engine.start = original
                self.works(engine)
                for byte in (0, 1, 3, 4, 9, 70):
                    engine.devices[0x36].refuses = byte
                    self.assertEqual(self.transfer(0x36, bytes(100))[0], NACK)
                    self.works(engine)

    def test_device_that_starts_late(self):
        engine = self.attach()
        engine.devices[0x34].absent = 3
        results = [self.transfer(0x34, [3], 2) for _ in range(5)]
        self.assertEqual([status for status, _ in results], [NACK, NACK, NACK, OK, OK])
        self.assertEqual(results[3][1], bytes([3, 4]))

    def test_disturbed_bus(self):
        for error in ERRORS:
            for extra in (0, NO_ACK):
                for out, count in (([3], 0), ([3], 2), ([], 2)):
                    engine = self.attach(error=error | extra)
                    self.assertEqual(self.transfer(0x34, out, count)[0], BUS)
                    self.assertEqual(engine.wire[-1], "stop")
                    self.works(engine)

    def test_long_answer(self):
        for surplus in (1, DEPTH - 1):
            engine = self.attach(surplus=surplus)
            self.assertEqual(self.transfer(0x34, [3], 2)[0], BUS)
            self.works(engine)

    def test_short_transfer(self):
        for out, count in ((bytes(100), 0), ([], 3)):
            engine = self.attach(short=True)
            self.assertEqual(self.transfer(0x34, out, count)[0], BUS)
            self.works(engine)

    def test_deadline(self):
        # The last word and the end of the command are waited for separately.
        for latency, expected in ((POLLS, OK), (POLLS + 1, TIMEOUT)):
            for out, count in (([3], 0), ([], 2), (range(100), 0), ([], 100), ([3], 9)):
                engine = self.attach(latency=latency)
                self.assertEqual(self.transfer(0x34, out, count)[0], expected, (latency, count))
                engine.latency = 1
                self.works(engine)

    def test_stuck_bus(self):
        for out, count in (([3], 0), ([3], 2), ([], 2), (range(100), 0)):
            # The report and the idle engine are waited for separately.
            for abort, silent in ((0, False), (0, True), (2*POLLS, False), (2*POLLS, True), (2*POLLS + 1, False),
                                  (None, False)):
                engine = self.attach(hangs=True, abort=abort, silent=silent)
                self.assertEqual(self.transfer(0x34, out, count)[0], TIMEOUT)
                if abort is None or abort > 2*POLLS:
                    # The command may still run, so nothing else may start.
                    engine.aborting = engine.abort = None
                    self.assertEqual(self.transfer(0x34, [3], 2)[0], CLOSED)
                    self.assertEqual(self.open(), BUSY)
                    engine.abort = 0
                    self.assertEqual(self.open(), OK)
                    # After that an unknown command is again one of somebody else.
                    engine.active = engine.foreign = True
                    self.assertEqual(self.open(), BUSY)
                    engine.active = engine.foreign = False
                    self.assertEqual(self.open(), OK)
                engine.hangs = False
                self.works(engine)

    def test_stuck_command_that_ends_by_itself(self):
        engine = self.attach(hangs=True, abort=None)
        self.assertEqual(self.transfer(0x34, count=2)[0], TIMEOUT)
        engine.hangs = False
        engine.tick()
        engine.rx.clear()
        # Nothing is left to stop, so this must not send an abort.
        self.assertEqual(self.open(), OK)
        self.works(engine)

    def test_words_left_after_an_abort(self):
        for left in (1, DEPTH):
            engine = self.attach(latency=1)
            # The device stops in the middle of a long read.
            original = engine.tick
            def tick():
                original()
                engine.hangs = engine.hangs or engine.moved >= 8
            engine.tick = tick
            write = engine.write
            def abort(at, value):
                write(at, value)
                if at == CONTROL:
                    engine.rx.extend([1]*left)
            engine.write = abort
            self.assertEqual(self.transfer(0x34, count=40)[0], TIMEOUT)
            engine.tick, engine.write, engine.hangs = original, write, False
            self.works(engine)

    def test_late_abort_report(self):
        # An abort that is only reported during the next command disturbs it.
        engine = self.attach(error=ABORTED)
        self.assertEqual(self.transfer(0x34, [3, 9])[0], BUS)
        self.works(engine)

    def test_damaged_accesses(self):
        for out, count in (([3], 2), (bytes(range(70)), 0), ([], 70)):
            engine = self.attach()
            first = engine.accesses
            self.assertEqual(self.transfer(0x34, out, count)[0], OK)
            for at in range(first + 1, engine.accesses + 1):
                # The engine loses its clock.
                device = self.attach(dies=at)
                status, _ = self.transfer(0x34, out, count)
                self.assertIn(status, (BUSY, BUS, TIMEOUT))
                self.assertEqual(self.transfer(0x34, [3], 2)[0], BUSY if status == BUSY else CLOSED)
                # A single read fails. A lost data word looks like real data.
                device = self.attach(bad_read=at)
                pointer = out[0] if out else 0
                status, data = self.transfer(0x34, out, count)
                self.assertIn(status, (OK, BUSY, BUS))
                if device.lost_at == EVENTS:
                    self.assertEqual(status, OK)
                if status == OK and count and device.lost_at != RX:
                    self.assertEqual(data, bytes(range(pointer, pointer + count)))
                if status == OK and not count:
                    self.assertEqual(device.devices[0x34].registers[:69], out[1:])
                self.works(device)

    def test_damaged_open(self):
        engine = self.attach()
        for at in range(1, engine.accesses + 1):
            engine = self.connect()
            engine.dies = at
            self.assertIn(self.open(), (PROTOCOL, NO_FIFO, BUSY))
            self.assertEqual(self.transfer(0x34, [3], 2)[0], CLOSED)

    def test_random_traffic(self):
        rng = random.Random(3)
        for _ in range(12):
            engine = self.attach(leftover=bool(rng.randrange(2)))
            seen = set()
            for _ in range(60):
                engine.latency = rng.choice((1, 1, 2, POLLS))
                engine.late = rng.randrange(3)
                address = rng.choice((0x34, 0x36, 0x5a, 0x35))
                out = [rng.randrange(256) for _ in range(rng.choice((0, 1, 1, 5, 80)))]
                count = rng.choice((0, 1, 2, 90)) if out else 2
                engine.error = rng.choice(ERRORS) if not rng.randrange(8) else 0
                failing, device = engine.error, engine.devices.get(address)
                model = device and device.registers[:]
                pointer = device and device.pointer
                status, data = self.transfer(address, out, count)
                engine.error = 0
                seen.add(status)
                self.assertEqual(status, NACK if device is None else BUS if failing else OK)
                if status == OK:
                    if out:
                        pointer = out[0]
                        for byte in out[1:]:
                            model[pointer] = byte
                            pointer = pointer + 1 & 255
                    self.assertEqual(device.registers, model)
                    self.assertEqual(data, bytes(model[pointer + i & 255] for i in range(count)))
            self.assertEqual(seen, {OK, NACK, BUS})


if __name__ == "__main__":
    unittest.main()
