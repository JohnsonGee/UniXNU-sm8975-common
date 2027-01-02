# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Play and record with the kit through a simulated ADSP and compare the samples on its wires."""
import math
import random
import struct
import unittest

import audio
from audio import ADSP, US, AudioService, packet
from bridge import Bridge, Violation
from remote import RemoteBridge
import test_glink as glink
from test_qrtr import Large

NOTHING, STARTED, PERIOD, ENDED, BROKEN = range(5)
I2S, CODEC, SLOTS = 1, 2, 3
BASE, STEP = 0x1_0200_0000, 0x10_0000  # memory of the streams as the ADSP sees it
STREAM = 0x10000000              # our first port
START = [audio.MAP, audio.OPEN, audio.SET, audio.SET, audio.PREPARE, audio.START]
RECORD_START = [audio.MAP, audio.OPEN, audio.SET, audio.PREPARE, audio.START]
END = [audio.STOP, audio.CLOSE, audio.UNMAP]


def endpoint(kind=SLOTS, group=0, index=1, rate=48000, bits=16, channels=2, **other):
    values = {"follows": 0, "clock": 0, "hertz": 0, "slots": 0, "count": 0, "width": 0, "mode": 0, "sync": 0, "delay": 0,
              "inverted": 0, "shared": 0, "lines": 1 if kind != CODEC else (1 << channels) - 1}
    if kind == SLOTS:
        values.update(slots=(1 << channels) - 1, count=max(channels, 2), width=32)
    values.update(other)
    return (kind, group, index, values["lines"], rate, bits, channels, *(values[name] for name in (
        "follows", "clock", "hertz", "slots", "count", "width", "mode", "sync", "delay", "inverted", "shared")))


def wave(channel, index, bits=16):
    """A different number for every sample of every channel, never zero"""
    return ((index*7 + channel*1009) % 0x7ffe + 1) * (-1 if channel % 2 else 1) << (bits - 16)


class Ram:
    """Memory of the streams. What is free cannot be reached."""

    def __init__(self, test):
        self.test = test

    def read(self, address, size):
        stream, at = divmod(address - BASE, STEP)
        (value,) = self.test.call("M", stream, at, size)
        return value.to_bytes(size + 1, "big")[1:] if size else b""

    def write(self, address, data):
        stream, at = divmod(address - BASE, STEP)
        self.test.call("N", stream, at, len(data), int.from_bytes(b"\1" + data, "big"))


class AudioTest(Bridge):
    source = RemoteBridge.source + " ArtAudio/Gpr.c ArtAudio/Graph.c ArtAudio/Audio.c"
    harness = "audio.c"

    def attach(self, ready=0, sizes=(64, 64, 512, 1024)):
        device = self.start(Large())
        self.assertEqual(self.call("o", device.size), [1])
        self.dsp = AudioService(device, 0x1000, Ram(self))
        self.dsp.ready = ready
        self.assertEqual(self.call("H"), [1, 1])
        self.dsp.start()
        self.plans, self.fill, self.taken, self.short = {}, {}, {}, {}
        self.dsp.name(self.dsp.number, "adsp_apps")
        self.dsp.say(glink.OPEN_SEEN, 2)
        self.dsp.lend(*sizes)
        return self.dsp

    def connect(self, **options):
        dsp = self.attach(**options)
        self.assertEqual(self.run_all(), [])
        self.assertEqual(self.state(), [1, 0, 0, 0, 0])
        dsp.log.clear()
        return dsp

    def state(self):
        return self.call("j")

    def plan(self, stream, record=0, rate=48000, bits=16, channels=2, frames=480, periods=4, **wire):
        place = wire.pop("place", None) or endpoint(**wire)
        self.plans[stream] = record, rate, bits, channels, frames, periods
        address = BASE + stream*STEP
        return self.call("S", stream, *self.plans[stream], address & 0xffffffff, address >> 32, *place)[0]

    def event(self):
        """Periods are filled from self.fill, which maps a stream to a function, or are added to self.taken."""
        event, stream, at, frames, failed = self.call("x")
        if event == PERIOD:
            record, _, bits, channels, *_ = self.plans[stream]
            letter, width = ("h", 2) if bits == 16 else ("i", 4)
            if record:
                (value,) = self.call("M", stream, at, frames*channels*width)
                data = value.to_bytes(frames*channels*width + 1, "big")[1:]
                values = struct.unpack(f"<{frames*channels}{letter}", data)
                self.taken.setdefault(stream, []).extend(zip(*[iter(values)]*channels))
            elif stream in self.fill:
                made = self.fill[stream](frames)
                data = struct.pack(f"<{len(made)*channels}{letter}", *(v for frame in made for v in frame))
                self.call("N", stream, at, len(data), int.from_bytes(b"\1" + data, "big"))
                frames = len(made)
            else:
                return event, stream, frames
            self.assertEqual(self.call("V", stream, frames), [1])
            return True
        return event and ((event, stream, failed) if event == ENDED else (event, stream) if event == STARTED else (event,))

    def drain(self):
        events = []
        while event := self.event():
            if event is not True:
                events.append(event)
        return events

    def run_all(self):
        """What the owner of the link does"""
        events = []
        while True:
            events += self.drain()
            found, fed = self.call("g")
            if found in (glink.NOTHING, glink.FAILED):
                return events + self.drain()
            self.assertEqual(fed, 1)

    def go(self, ms, step=1):
        """Time passes for both sides."""
        events = []
        for _ in range(0, ms, step):
            self.dsp.advance(step)
            self.call("T", step)
            events += self.run_all()
        return events

    def player(self, channels=2, bits=16, make=wave):
        """Something that plays one wave without an end"""
        place = [0]

        def more(frames):
            first = place[0]
            place[0] += frames
            return [tuple(make(c, i, bits) for c in range(channels)) for i in range(first, first + frames)]
        return more

    def heard(self, kind=SLOTS, group=0, index=1):
        """What was played, without the silence in front"""
        frames = self.dsp.heard.get(({I2S: "i2s", CODEC: "codec", SLOTS: "slots"}[kind], group, index), [])
        return self.sound(frames)

    def sound(self, frames):
        first = next((i for i, frame in enumerate(frames) if any(frame)), len(frames))
        return frames[first:]

    def same(self, frames, channels=2, bits=16, least=1000):
        self.assertGreater(len(frames), least)
        self.assertEqual(frames, [tuple(wave(c, i, bits) for c in range(channels)) for i in range(len(frames))])

    # Start and stop

    def test_loopback(self):
        """A known wave is played and recorded from the same wire, bit by bit."""
        dsp = self.connect()
        self.fill[0] = self.player()
        self.assertEqual((self.plan(0), self.plan(1, record=1)), (1, 1))
        self.assertEqual(sorted(self.run_all()), [(STARTED, 0), (STARTED, 1)])
        self.assertEqual(sorted(dsp.log), sorted(START + RECORD_START + [audio.WRITE]*4 + [audio.READ]*4))
        self.assertEqual(self.go(100), [])
        self.same(self.heard(), least=4700)
        self.same(self.sound(self.taken[1]), least=3000)
        self.call("E", 0)
        self.call("E", 1)
        dsp.log.clear()
        self.assertEqual(sorted(self.run_all()), [(ENDED, 0, 0), (ENDED, 1, 0)])
        self.assertEqual((sorted(dsp.log), dsp.maps, dsp.graphs), (sorted(END*2), {}, {}))
        self.assertEqual(self.state(), [1, 0, 0, 0, 0])


    def play(self, stream=0, **options):
        """One stream that runs and has something to play"""
        self.fill[stream] = self.player(options.get("channels", 2), options.get("bits", 16))
        self.assertEqual(self.plan(stream, **options), 1)
        self.assertEqual(self.run_all(), [(STARTED, stream)])

    def finish(self, stream=0, failed=0):
        self.call("E", stream)
        self.assertEqual(self.run_all(), [(ENDED, stream, failed)])

    def over(self):
        """The ADSP has nothing of ours any more."""
        self.assertEqual((self.dsp.maps, self.dsp.graphs, self.dsp.clocks, self.state()[4]), ({}, {}, {}, 0))

    def test_commands(self):
        """Every command of a stream is there once and in the right order."""
        dsp = self.connect()
        clock = {"clock": 0x500, "hertz": 3072000}
        for record, start in ((0, START), (1, RECORD_START)):
            self.fill[0] = lambda frames: []
            self.assertEqual((self.plan(0, record, **clock), self.run_all()), (1, [(STARTED, 0)]))
            self.assertEqual(dsp.clocks, {0x500: 3072000})
            self.finish()
            commands = [opcode for opcode in dsp.log if opcode < audio.WRITE]
            self.assertEqual(commands, [audio.MAP, audio.CLOCK_ON, *start[1:], audio.STOP, audio.CLOSE, audio.CLOCK_OFF,
                                        audio.UNMAP])
            dsp.log.clear()
            self.over()

    def test_not_ready(self):
        """The services may come later than the channel. We ask again each second, but not for ever."""
        dsp = self.attach(ready=3)
        self.assertEqual((self.run_all(), self.state()[0], self.plan(0)), ([], 0, 0))
        for asked in (1, 2):
            self.assertEqual((self.go(999, 999), len(dsp.log), self.state()[0]), ([], asked, 0))
            self.assertEqual((self.go(1), len(dsp.log)), ([], asked + 1))
        self.assertEqual((self.go(5000, 1000), len(dsp.log), self.state()[0]), ([], 3, 1))
        self.play()

    def test_never_ready(self):
        for silent in (False, True):
            dsp = self.attach(ready=1000)
            if silent:
                dsp.mute.add(audio.STATE)
            self.assertEqual(self.go(400000, 1000), [])
            self.assertEqual((len(dsp.log), self.state()), (60, [0, 0, 0, 0, 0]))

    # Samples

    def test_channels(self):
        """Every channel stays in its place, with every size of a sample."""
        for channels in (1, 2, 3, 4, 5, 6, 8):
            for bits in (16, 24, 32):
                with self.subTest(channels=channels, bits=bits):
                    dsp = self.connect()
                    wire = endpoint(channels=channels, bits=bits)
                    self.assertEqual(self.plan(1, 1, channels=channels, bits=bits, place=wire), 1)
                    self.assertEqual(self.run_all(), [(STARTED, 1)])
                    self.play(channels=channels, bits=bits, place=wire)
                    self.assertEqual(self.go(40), [])
                    graph = dsp.graphs[0x4001]
                    self.assertEqual(graph.memory, audio.Format(48000, bits, audio.PLACES[channels]))
                    self.same(self.heard(), channels, bits, 1800)
                    self.same(self.sound(self.taken[1]), channels, bits, 800)

    def test_other_channels(self):
        """The format of the device is not that of the samples. Nothing changes sides."""
        cases = (((1, 16), (2, 16), lambda a: (a, a)), ((2, 16), (4, 32), lambda a, b: (a << 16, b << 16, 0, 0)),
                 ((2, 24), (2, 16), lambda a, b: (a >> 8, b >> 8)), ((6, 32), (2, 24), lambda a, b, *_: (a >> 8, b >> 8)))
        for (channels, bits), (out, wide), made in cases:
            with self.subTest(channels=channels, out=out):
                self.connect()
                self.play(channels=channels, bits=bits, place=endpoint(channels=out, bits=wide))
                self.go(30)
                heard = self.heard()
                self.assertGreater(len(heard), 1400)
                self.assertEqual(heard, [made(*(wave(c, i, bits) for c in range(channels))) for i in range(len(heard))])
        # The other way around, from two microphones
        dsp = self.connect()
        dsp.sources["codec", 3, 0] = lambda channel, index: wave(channel, index, 32)
        self.assertEqual(self.plan(2, 1, place=endpoint(CODEC, 3, 0, bits=32)), 1)
        self.go(50)
        first = self.taken[2][0][0] // 7
        self.assertEqual(self.taken[2], [(wave(0, i), wave(1, i)) for i in range(first, first + len(self.taken[2]))])
        self.assertGreater(len(self.taken[2]), 1900)

    def test_rates(self):
        """A tone keeps its pitch and its length when the device has another rate."""
        for rate, wire, record in ((44100, 48000, 0), (48000, 44100, 0), (16000, 48000, 0), (96000, 48000, 0),
                                   (16000, 48000, 1), (44100, 48000, 1), (96000, 48000, 1)):
            with self.subTest(rate=rate, wire=wire, record=record):
                dsp = self.connect()
                made, taken = (wire, rate) if record else (rate, wire)

                def tone(channel, index, _=16):
                    return round(20000*math.sin(2*math.pi*(500 << channel)*index/made))
                self.fill[0] = self.player(make=tone)
                dsp.sources["slots", 0, 1] = tone
                self.assertEqual(self.plan(0, record, rate, frames=rate // 100, place=endpoint(rate=wire)), 1)
                self.go(200)
                frames = self.taken[0] if record else dsp.heard["slots", 0, 1]
                self.assertGreater(len(frames), 0.15*taken)
                for channel in range(2):
                    values = [frame[channel] for frame in frames[taken // 100:]]
                    turns = sum(a < 0 <= b for a, b in zip(values, values[1:]))
                    self.assertAlmostEqual(turns*taken/len(values), 500 << channel, delta=20)
                    self.assertAlmostEqual(max(values), 20000, delta=600)

    def test_endpoints(self):
        """What the board says about an interface arrives there."""
        dsp = self.connect()
        cases = ((endpoint(I2S, 0, 2, lines=3), (0, 2, 3, 1)), (endpoint(I2S, 1, 0, channels=1, follows=1), (1, 0, 1, 0)),
                 (endpoint(CODEC, 1, 4, lines=0x22), (1, 4, 0x22)),
                 (endpoint(SLOTS, 1, 3, rate=96000, channels=4, slots=0xf0, count=8, width=24, mode=0, sync=1, delay=1),
                  (1, 3, 0, 0, 0xf0, 8, 24, 1, 96000, 1, 1, 0, 1, 0, 0, 0)),
                 (endpoint(SLOTS, 0, 4, channels=4, slots=3, lines=3, count=2, mode=2, sync=2, delay=2, inverted=1,
                           shared=1, follows=1), (0, 4, 2, 1, 3, 2, 32, 3, 48000, 0, 2, 1, 2, 1, 0, 0)))
        for place, want in cases:
            for record in (0, 1):
                self.fill[3] = lambda frames: []
                self.assertEqual((self.plan(3, record, place=place), self.run_all()), (1, [(STARTED, 3)]))
                (graph,) = dsp.graphs.values()
                self.assertEqual(graph.setting(0 if record else 3, "interface"), want)
                self.finish(3)

    def test_missing_samples(self):
        """What the program does not fill is silence and never something old."""
        dsp = self.connect()
        more, sizes = self.player(), iter([480, 100, 0, 480, 1] + [480]*99)
        self.fill[0] = lambda frames: more(next(sizes))
        self.assertEqual((self.plan(0), self.run_all()), (1, [(STARTED, 0)]))
        self.assertEqual(self.go(60), [])
        played = [(wave(0, i), wave(1, i)) for i in range(2000)]
        none = [(0, 0)]
        want = played[:580] + none*(380 + 480) + played[580:1061] + none*479 + played[1061:1541]
        self.assertEqual(dsp.heard["slots", 0, 1][:len(want)], want)
        self.assertEqual(self.state()[3], 380 + 480 + 479)

    def test_late_samples(self):
        """A program that comes too late leaves a pause. Nothing is played twice and nothing is lost."""
        dsp = self.connect()
        self.play()
        self.go(20)
        dsp.advance(200)             # nobody looks at what came back
        self.call("T", 200)
        self.assertEqual(self.go(100), [])
        frames = dsp.heard["slots", 0, 1]
        pause = len(frames) - 120*48
        self.assertGreater(pause, 150*48)
        self.same([frame for frame in frames if frame != (0, 0)], least=5000)
        gaps = sum(a != (0, 0) and b == (0, 0) for a, b in zip(frames, frames[1:]))
        self.assertEqual(gaps, 1)

    def test_periods(self):
        """A program may keep some periods and return them in order."""
        self.connect()
        self.assertEqual((self.plan(0, periods=3), self.run_all()), (1, [(STARTED, 0)] + [(PERIOD, 0, 480)]*3))
        self.assertEqual([self.call("V", 0, 480) for _ in range(4)], [[1], [1], [1], [0]])
        self.assertEqual(self.go(9), [])
        self.assertEqual(self.go(2), [(PERIOD, 0, 480)])
        self.assertEqual(self.go(30), [(PERIOD, 0, 480)]*2)
        self.assertEqual(self.call("V", 0, 10000), [1])
        self.assertEqual(self.state()[3], 0)

    def test_recording_parts(self):
        """A buffer may come back with less in it, or with nothing."""
        dsp = self.connect()
        self.assertEqual((self.plan(0, 1, periods=2), self.run_all()), (1, [(STARTED, 0)]))
        (graph,) = dsp.graphs.values()
        for count, offset in ((5, 0), (0, 0), (7, 12), (480, 0), (0, 1920)):
            token, port, handle, address, _ = graph.buffers.pop(0)
            values = [(i, -i) for i in range(count)]
            dsp.ram.write(address + offset, struct.pack(f"<{2*count}h", *(v for pair in values for v in pair)))
            dsp.push(graph.chain[3], port, token, audio.FILLED, 0, address & 0xffffffff, address >> 32, handle, 4*count,
                     offset, *[0]*9)
            self.taken.clear()
            self.assertEqual((self.run_all(), self.taken[0], len(graph.buffers)), ([], values, 2))

    # The end

    def test_nothing_after_the_end(self):
        """Buffers that come back after a stop are for nobody, even if a new stream runs in the same place."""
        for keep in (False, True):
            dsp = self.connect()
            dsp.keep = keep
            self.play()
            self.go(35)
            dsp.late = []
            self.go(20)
            self.assertTrue(dsp.late)
            self.finish()
            self.over()
            late, dsp.late = dsp.late, None
            self.assertEqual(self.run_all(), [])
            dsp.heard.clear()
            # The same numbers, memory and ports once more, and only then the old answers
            self.play()
            self.assertEqual(self.call("V", 0, 1), [0])
            for words in late:
                dsp.push(*words)
            self.assertEqual(self.run_all(), [])
            self.assertEqual(self.go(50), [])
            self.same(self.heard(), least=2000)
            self.assertEqual(self.state(), [1, 0, 0, 0, 1])

    def test_stop_at_every_step(self):
        """A stop during the start takes back what was done so far, and nothing was ever reported."""
        clock = {"clock": 1, "hertz": 2}
        undo = [audio.STOP, audio.CLOSE, audio.CLOCK_OFF, audio.UNMAP]
        for opcode, rest in ((audio.MAP, undo[3:]), (audio.CLOCK_ON, undo[2:]), (audio.OPEN, undo[1:]),
                             (audio.SET, undo[1:]), (audio.PREPARE, undo[1:]), (audio.START, undo)):
            with self.subTest(hex(opcode)):
                dsp = self.connect()
                dsp.slow.add(opcode)
                self.assertEqual((self.plan(0, **clock), self.run_all(), len(dsp.held)), (1, [], 1))
                self.call("E", 0)
                self.call("E", 0)
                self.assertEqual((self.run_all(), dsp.log[-1]), ([], opcode))
                dsp.log.clear()
                dsp.log.append(opcode)
                dsp.resume()
                self.assertEqual((self.run_all(), dsp.log), ([(ENDED, 0, 0)], [opcode, *rest]))
                self.over()
                self.play()

    def test_memory_is_kept(self):
        """The memory of a stream is not free before the ADSP has said so."""
        for opcode in END:
            dsp = self.connect()
            self.play()
            dsp.slow.add(opcode)
            self.call("E", 0)
            self.assertEqual((self.run_all(), self.go(4000, 100), self.state()[4]), ([], [], 1))
            self.assertEqual(self.plan(0), 0)
            dsp.resume()
            self.assertEqual(self.run_all(), [(ENDED, 0, 0)])
            self.over()

    # Errors

    def test_refused_commands(self):
        """A refused command ends its stream, and the other one plays on."""
        clock = {"clock": 1, "hertz": 2}
        undo = [audio.CLOSE, audio.CLOCK_OFF, audio.UNMAP]
        for opcode, rest in ((audio.MAP, []), (audio.CLOCK_ON, undo[2:]), (audio.OPEN, undo[1:]), (audio.SET, undo),
                             (audio.PREPARE, undo), (audio.START, undo)):
            with self.subTest(hex(opcode)):
                dsp = self.connect()
                self.play(1, index=5)
                dsp.refuse[opcode] = 3
                dsp.log.clear()
                self.assertEqual((self.plan(0, **clock), self.run_all()), (1, [(ENDED, 0, 1)]))
                commands = [o for o in dsp.log if o < audio.WRITE]
                self.assertEqual(commands[commands.index(opcode):], [opcode, *rest])
                self.assertEqual(self.go(50), [])
                self.same(self.heard(index=5), least=2000)
                dsp.refuse.clear()
                self.play(**clock)

    def test_refused_end(self):
        """If the ADSP does not let go of the memory it has to be turned off."""
        for opcode, result in ((audio.STOP, [(ENDED, 0, 1)]), (audio.CLOSE, [(BROKEN,)]), (audio.UNMAP, [(BROKEN,)]),
                               (audio.CLOCK_OFF, [(ENDED, 0, 1)])):
            with self.subTest(hex(opcode)):
                dsp = self.connect()
                self.play(clock=1, hertz=2)
                dsp.refuse[opcode] = 3
                dsp.halt(dsp.graphs[0x4001]) if opcode == audio.STOP else None
                self.call("E", 0)
                self.assertEqual((self.run_all(), self.run_all()), (result, []))
                if result != [(BROKEN,)]:
                    self.assertEqual(self.state()[4], 0)
                    continue
                self.assertEqual((self.state()[4], self.plan(1, index=7)), (1, 0))
                self.restart(1)

    def restart(self, failed):
        """The ADSP was turned off and starts again."""
        self.call("W")
        self.assertEqual((self.drain(), self.state()[4]), ([(ENDED, 0, failed)], 0))
        self.dsp.restart()
        self.assertEqual(self.call("H"), [1, 1])
        self.dsp.at = self.dsp.device.mine[glink.OUT][0] and self.dsp.at
        self.dsp.cursor(2, 0)
        self.dsp.cursor(3, 0)
        self.dsp.name(self.dsp.number, "adsp_apps")
        self.dsp.say(glink.OPEN_SEEN, 2)
        self.dsp.lend(64, 64, 512, 1024)
        self.assertEqual(self.run_all(), [])
        self.play()

    def test_unanswered_commands(self):
        """Without an answer nobody knows who has the memory. So it stays taken until the ADSP is off."""
        for opcode in (audio.MAP, audio.CLOCK_ON, audio.OPEN, audio.SET, audio.PREPARE, audio.START, *END):
            with self.subTest(hex(opcode)):
                dsp = self.connect()
                dsp.mute.add(opcode)
                self.assertEqual(self.plan(0, clock=1, hertz=2), 1)
                self.fill[0] = lambda frames: []
                started = [(STARTED, 0)] if opcode in END else []
                self.assertEqual(self.run_all(), started)
                if started:
                    self.call("E", 0)
                    self.assertEqual(self.run_all(), [])
                self.assertEqual(self.go(4999, 4999), [])
                count = len(dsp.log)
                self.assertEqual(self.go(1), [(BROKEN,)])
                self.assertEqual((self.go(20000, 1000), len(dsp.log), self.state()[4]), ([], count, 1))
                self.restart(0 if started else 1)

    def test_refused_buffers(self):
        for record in (0, 1):
            dsp = self.connect()
            self.fill[0] = self.player()
            dsp.refuse[audio.READ if record else audio.WRITE] = 2
            self.assertEqual((self.plan(0, record), self.run_all()), (1, [(STARTED, 0), (ENDED, 0, 1)]))
            self.over()

    def test_wrong_buffers(self):
        """An answer that names another place ends the stream, and one for nobody changes nothing."""
        place = BASE & 0xffffffff, BASE >> 32, 0x11
        play, record = (0x6001, STREAM), (0x6004, STREAM)
        cases = ((0, play, audio.WRITTEN, (*place, 1)), (0, play, audio.WRITTEN, (place[0] + 4, *place[1:], 0)),
                 (0, play, audio.WRITTEN, (place[0], 0, 0x11, 0)), (0, play, audio.WRITTEN, (*place[:2], 0x12, 0)),
                 (1, record, audio.FILLED, (1, *place, 4, 0)), (1, record, audio.FILLED, (0, *place, 1924, 0)),
                 (1, record, audio.FILLED, (0, *place, 4, 1920)), (1, record, audio.FILLED, (0, *place, 2, 0)),
                 (1, record, audio.FILLED, (0, *place, 4, 2)), (1, record, audio.FILLED, (0, *place, 0xfffffffc, 8)))
        for recording, (source, target), opcode, words in cases:
            with self.subTest(words):
                dsp = self.connect()
                self.fill[0] = lambda frames: []
                self.assertEqual((self.plan(0, recording), self.run_all()), (1, [(STARTED, 0)]))
                dsp.push(source, target, 0, opcode, *words)
                self.assertEqual((self.run_all(), self.state()[1]), ([(ENDED, 0, 1)], 0))
                self.over()
        dsp = self.connect()
        self.play()
        good = (*place, 0)
        strays = ((0x6002, STREAM, 0, audio.WRITTEN, *good), (0x6001, STREAM + 4, 0, audio.WRITTEN, *good),
                  (0x6001, STREAM - 1, 0, audio.WRITTEN, *good), (0x6001, STREAM, 4, audio.WRITTEN, *good),
                  (0x6001, STREAM, 15, audio.WRITTEN, *good), (0x6001, STREAM, 0, audio.FILLED, 0, *good, 0, 0),
                  (0x6001, STREAM, 0, audio.WRITTEN, *place), (0x6001, STREAM, 0, audio.RESULT, audio.WRITE, 0),
                  (0x6001, STREAM, 0, audio.RESULT), (0x6001, STREAM, 0, 0x1234, *good), (1, 1, 0, audio.RESULT, 0, 0),
                  (1, 1, 0, 0x02001006), (1, 1, 5, audio.MAPPED, 1), (2, 2, 5, audio.CLOCKED_ON, 0, 0))
        for words in strays:
            dsp.push(*words)
            self.assertEqual(self.run_all(), [])
        self.assertEqual((self.go(50), self.state()), ([], [1, len(strays), 0, 0, 1]))
        self.same(self.heard(), least=2000)

    def test_wrong_answers(self):
        """Only the answer to the question counts."""
        dsp = self.connect()
        dsp.slow.add(audio.MAP)
        self.assertEqual((self.plan(0), self.run_all()), (1, []))
        ((source, target, token, *_),) = dsp.held
        wrong = ((1, 1, token + 1, audio.MAPPED, 5), (2, 1, token, audio.MAPPED, 5), (1, 2, token, audio.MAPPED, 5),
                 (1, 1, token, audio.MAPPED), (1, 1, token, audio.RESULT, audio.MAP, 0),
                 (1, 1, token, audio.RESULT, audio.OPEN, 1), (1, 1, token, audio.RESULT, audio.MAP),
                 (1, 1, token, audio.STATE_IS, 1), (1, 1, token, audio.CLOCKED_ON, 0, 0))
        for words in wrong:
            dsp.push(*words)
            self.assertEqual((self.run_all(), len(dsp.held)), ([], 1))
        self.assertEqual(self.state()[1], len(wrong))
        dsp.resume()
        self.fill[0] = self.player()
        self.assertEqual(self.run_all(), [(STARTED, 0)])
        # Zero stands for no memory, so it could never be taken back.
        dsp = self.connect()
        dsp.slow.add(audio.MAP)
        self.assertEqual((self.plan(0), self.run_all()), (1, []))
        dsp.push(1, 1, dsp.held[0][2], audio.MAPPED, 0)
        self.assertEqual(self.run_all(), [(BROKEN,)])

    def test_wrong_packets(self):
        dsp = self.connect()
        self.play()
        good = 1, 1, 0, 0x02001006, 7
        wrong = [packet(*good, header=(2, 6)), packet(*good, header=(0, 5)), packet(*good, header=(0, 8)),
                 packet(*good, size=32), packet(*good, size=24), packet(*good, domains=(ADSP, US)), packet(*good)[:20],
                 packet(*good, domains=(US, 1)), packet(*good) + b"1234", packet(*good, size=0), b"", b"1"]
        for data in wrong[:-2]:
            dsp.send(data)
            self.assertEqual(self.run_all(), [])
        # The size without the last bytes is right if they only fill up a word, and a longer header is skipped.
        dsp.send(packet(*good, header=(1, 7)))
        self.assertEqual(self.run_all(), [])
        self.assertEqual((self.state()[1:3], len(dsp.credits)), ([1, len(wrong) - 2], 20))
        self.go(50)
        self.same(self.heard(), least=2000)

    def test_silent_buffers(self):
        """Buffers that do not come back for five seconds end a stream, but a pause of the program does not."""
        dsp = self.connect()
        self.play()
        dsp.late = []
        self.assertEqual(self.go(4900, 100), [])
        self.assertEqual(self.go(200, 100), [(ENDED, 0, 1)])
        self.over()
        dsp = self.connect()
        self.assertEqual((self.plan(0), self.run_all()), (1, [(STARTED, 0)] + [(PERIOD, 0, 480)]*4))
        self.assertEqual(self.go(20000, 1000), [])
        self.assertEqual(self.call("V", 0, 480), [1])
        self.assertEqual(self.go(20), [(PERIOD, 0, 480)])

    def test_shared_clock(self):
        """Two streams with one clock turn it on once, and the last one turns it off."""
        dsp = self.connect()
        clock = {"clock": 0x500, "hertz": 3072000}
        self.play(**clock)
        self.assertEqual((self.plan(1, 1, **clock), self.plan(2, 1, index=2, clock=0x500, hertz=5)), (1, 0))
        self.assertEqual(self.run_all(), [(STARTED, 1)])
        self.finish(0)
        self.assertEqual(dsp.clocks, {0x500: 3072000})
        self.finish(1)
        self.assertEqual((dsp.log.count(audio.CLOCK_ON), dsp.log.count(audio.CLOCK_OFF)), (1, 1))
        self.over()

    def test_lost_channel(self):
        dsp = self.connect()
        dsp.say(glink.CLOSE, dsp.number)
        self.assertEqual((self.run_all(), self.state(), self.plan(0)), ([], [0, 0, 0, 0, 0], 0))
        dsp = self.connect()
        self.play()
        dsp.say(glink.CLOSE, dsp.number)
        self.assertEqual((self.run_all(), self.run_all(), self.state()[4]), ([(BROKEN,)], [], 1))
        self.restart(1)

    def test_no_buffers(self):
        """A command waits until the ADSP has room for it, but not longer than for an answer."""
        dsp = self.connect(sizes=(64,))
        self.fill[0] = self.player()
        self.assertEqual((self.plan(0), self.run_all()), (1, []))
        self.assertEqual((dsp.log, len(dsp.wants)), ([audio.MAP], 1))
        self.assertEqual(self.go(4000, 1000), [])
        dsp.lend(1024)
        self.assertEqual(self.run_all(), [(STARTED, 0)])
        dsp = self.connect(sizes=(64,))
        self.assertEqual((self.plan(0), self.run_all(), self.go(5000, 1000)), (1, [], [(BROKEN,)]))
        self.restart(1)

    def test_many_streams(self):
        """Four streams start, run and end at the same time, again and again."""
        dsp = self.connect()
        for turn in range(3):
            dsp.heard.clear()
            for stream in range(4):
                self.fill[stream] = self.player()
                self.assertEqual(self.plan(stream, index=stream), 1)
            self.assertEqual(sorted(self.run_all()), [(STARTED, i) for i in range(4)])
            self.go(30)
            for stream in range(4):
                self.same(self.heard(index=stream), least=1300)
                self.call("E", stream)
            self.assertEqual(sorted(self.run_all()), [(ENDED, i, 0) for i in range(4)])
            self.over()

    def test_random(self):
        """Any order of starts, pauses and stops. The simulated ADSP checks every command."""
        for seed in range(6):
            with self.subTest(seed=seed):
                rng = random.Random(seed)
                dsp = self.connect()
                running, mine = {}, {}
                for _ in range(120):
                    stream = rng.randrange(4)
                    if stream not in running and rng.random() < 0.5:
                        record = rng.randrange(2)
                        more = self.player()
                        self.fill[stream] = lambda frames, more=more: more(rng.choice((frames, frames, 0, rng.randrange(frames))))
                        place = endpoint(index=stream, clock=rng.choice((0, 7)), hertz=0)
                        place = (*place[:9], 48000 if place[8] else 0, *place[10:])
                        self.assertEqual(self.plan(stream, record, frames=rng.choice((48, 480)), periods=rng.randrange(2, 9),
                                                   place=place), 1)
                        running[stream] = False
                        mine[stream] = len(dsp.heard.get(("slots", 0, stream), []))
                    elif stream in running and rng.random() < 0.3:
                        self.call("E", stream)
                        running[stream] = True
                    if rng.random() < 0.2:
                        dsp.late = None if dsp.late is not None else []
                    for event in self.go(rng.randrange(15)) + self.run_all():
                        self.assertIn(event[0], (STARTED, ENDED))
                        if event[0] == ENDED:
                            self.assertEqual(event[2], 0)
                            self.assertTrue(running.pop(event[1]))
                            frames = dsp.heard.get(("slots", 0, event[1]), [])[mine[event[1]]:]
                            self.same([f for f in frames if f != (0, 0)], least=-1)
                for stream in running:
                    self.call("E", stream)
                self.run_all()
                self.over()
                self.assertEqual(self.state()[1:3], [0, 0])


if __name__ == "__main__":
    unittest.main()
